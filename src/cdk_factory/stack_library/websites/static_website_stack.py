"""
Geek Cafe, LLC
Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import aws_cdk
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_route53 as route53
from aws_cdk import aws_s3 as s3
from aws_cdk import aws_s3_deployment
from aws_cdk import aws_ssm as ssm
from aws_lambda_powertools import Logger

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.constructs.cloudfront.cloudfront_distribution_construct import (
    CloudFrontDistributionConstruct,
)
from cdk_factory.constructs.s3_buckets.s3_bucket_construct import S3BucketConstruct
from cdk_factory.interfaces.istack import IStack
from cdk_factory.stack.stack_module_registry import register_stack
from cdk_factory.workload.workload_factory import WorkloadConfig

logger = Logger(__name__)


@register_stack("cdn_stack")
@register_stack("website_library_module")
@register_stack("static_website_stack")
class StaticWebSiteStack(IStack):
    """
    A static website stack.
    """

    def __init__(
        self,
        scope,
        id,  # pylint: disable=redefined-builtin
        **kwargs,
    ):  # pylint: disable=useless-parent-delegation
        super().__init__(scope, id, **kwargs)

    def build(
        self,
        *,
        stack_config: StackConfig,
        deployment: DeploymentConfig,
        workload: WorkloadConfig,
    ) -> None:
        logger.info("Building static website stack")

        bucket = self.__get_s3_website_bucket(stack_config, deployment)

        # Use DNS aliases from environment settings if available; fallback to global config.
        dns: dict = stack_config.dictionary.get("dns", {})
        aliases: List[str] = dns.get("aliases", [])
        if isinstance(aliases, str):
            aliases = [a.strip() for a in aliases.split(",") if a.strip()]

        cert: dict = stack_config.dictionary.get("cert", {})
        alternate_names = cert.get("alternate_names")
        if isinstance(alternate_names, str):
            alternate_names = [
                a.strip() for a in alternate_names.split(",") if a.strip()
            ]
            cert["alternate_names"] = alternate_names

        certificate: Optional[acm.Certificate] = None
        hosted_zone: Optional[route53.IHostedZone] = None
        if dns.get("hosted_zone_id") or dns.get("hosted_zone_name"):
            if not aliases or not isinstance(aliases, list) or len(aliases) == 0:
                raise ValueError(
                    "DNS aliases are required and must be a non-empty list when "
                    "hosted_zone_id or hosted_zone_name is specified"
                )

            hosted_zone = self.__get_hosted_zone(
                hosted_zone_id=dns.get("hosted_zone_id", ""),
                hosted_zone_name=dns.get("hosted_zone_name", ""),
                deployment=deployment,
                stack_config=stack_config,
            )

            cert_domain_name = cert.get("domain_name")
            if cert_domain_name:
                certificate = acm.Certificate(
                    self,
                    id=deployment.build_resource_name("SiteCertificateWildPlus"),
                    domain_name=cert_domain_name,
                    validation=acm.CertificateValidation.from_dns(hosted_zone),
                    subject_alternative_names=cert.get("alternate_names"),
                )

        self.__setup_cloudfront_distribution(
            stack_config=stack_config,
            deployment=deployment,
            workload=workload,
            bucket=bucket,
            aliases=aliases,
            certificate=certificate,
            hosted_zone=hosted_zone,
        )

        # Note: Stack dependencies are handled by pipeline_factory, not here
        # Dependencies are resolved after all stacks are created so we have stack objects

    def __get_s3_website_bucket(
        self, stack_config: StackConfig, deployment: DeploymentConfig
    ) -> s3.IBucket:
        """
        Get or create S3 bucket based on configuration.

        Supports:
        - Creating new bucket (default)
        - Importing existing bucket by name
        - Importing existing bucket by ARN
        """
        bucket_config = stack_config.dictionary.get("bucket", {})
        create_bucket = bucket_config.get("create", True)

        if create_bucket:
            # Default behavior - create new bucket
            logger.info("Creating new S3 bucket for website")
            construct = S3BucketConstruct(
                self,
                id=deployment.build_resource_name("Website-Bucket"),
                stack_config=stack_config,
                deployment=deployment,
            )
            return construct.bucket
        else:
            # Import existing bucket
            bucket_name = bucket_config.get("name")
            bucket_arn = bucket_config.get("import_arn")

            if bucket_name:
                logger.info(f"Importing existing S3 bucket by name: {bucket_name}")
                return s3.Bucket.from_bucket_name(
                    self, deployment.build_resource_name("ImportedBucket"), bucket_name
                )
            elif bucket_arn:
                logger.info(f"Importing existing S3 bucket by ARN: {bucket_arn}")
                return s3.Bucket.from_bucket_arn(
                    self, deployment.build_resource_name("ImportedBucket"), bucket_arn
                )
            else:
                raise ValueError(
                    "When bucket.create=false, must provide either bucket.name or bucket.import_arn"
                )

    def __get_website_assets_path(
        self, stack_config: StackConfig, workload: WorkloadConfig
    ) -> Optional[str]:
        """
        Get the path to website assets.

        Returns None if assets deployment is disabled or assets config not provided.
        Raises ValueError if assets deployment is enabled but path not found.
        """
        assets_config = stack_config.dictionary.get("assets")

        # If no assets config provided, skip asset deployment
        if not assets_config:
            logger.info(
                "No assets configuration found - skipping asset path resolution"
            )
            return None

        # Check if deployment is explicitly disabled
        deploy_assets = assets_config.get("deploy", True)
        if not deploy_assets:
            logger.info("Asset deployment disabled - skipping asset path resolution")
            return None

        # Get path from assets config or fallback to legacy src.path
        source = assets_config.get("path") or stack_config.dictionary.get(
            "src", {}
        ).get("path")

        if not source:
            raise ValueError(
                "assets.path or src.path is required when assets.deploy=true (default)"
            )

        for base in workload.paths:
            if base is None:
                continue
            candidate = Path(os.path.join(str(Path(base)), source)).resolve()

            if candidate.exists():
                return str(candidate)
        raise ValueError(f"Could not find the source path for static site: {source}")

    def __setup_cloudfront_distribution(
        self,
        *,
        stack_config: StackConfig,
        deployment: DeploymentConfig,
        workload: WorkloadConfig,
        bucket: s3.IBucket,
        aliases: List[str],
        certificate: Optional[acm.Certificate] = None,
        hosted_zone: Optional[route53.IHostedZone] = None,
    ) -> None:
        # Get configuration for assets and CloudFront
        assets_config = stack_config.dictionary.get("assets")
        cloudfront_config = stack_config.dictionary.get("cloudfront", {})

        # If assets config not provided, default to no deployment (CDN-only mode)
        if assets_config:
            deploy_assets = assets_config.get("deploy", True)
            enable_versioning = assets_config.get("enable_versioning", True)
        else:
            deploy_assets = False
            enable_versioning = False

        invalidate_on_deploy = cloudfront_config.get(
            "invalidate_on_deploy", deploy_assets
        )
        restrict_to_known_hosts = cloudfront_config.get("restrict_to_known_hosts", True)

        # Determine version/path for CloudFront origin
        version = None  # Default to no subdirectory (bucket root)
        assets_path = None

        if deploy_assets:
            assets_path = self.__get_website_assets_path(stack_config, workload)
            if enable_versioning and assets_path:
                version = self.__get_version_number(assets_path)
                logger.info(f"👉 WEBSITE VERSION NUMBER: {version}")
                logger.info(f"👉 CloudFront origin path: /{version}")
            else:
                logger.info(
                    "👉 Asset versioning disabled - CloudFront serving from bucket root"
                )
        else:
            logger.info(
                "👉 Asset deployment disabled - CloudFront serving from bucket root"
            )

        # Build CloudFront distribution kwargs
        cf_kwargs = {
            "scope": self,
            "id": deployment.build_resource_name("CloudFrontDistribution"),
            "source_bucket": bucket,
            "aliases": aliases,
            "certificate": certificate,
            "restrict_to_known_hosts": restrict_to_known_hosts,
            "stack_config": stack_config,
        }

        # Only set source_bucket_sub_directory if we have a version
        if version:
            cf_kwargs["source_bucket_sub_directory"] = version

        cloudfront_distribution = CloudFrontDistributionConstruct(**cf_kwargs)

        # Deploy website assets to S3 if configured
        if deploy_assets and assets_path:
            logger.info(f"Deploying assets from {assets_path} to S3")

            runtime_config = self.__runtime_config_source(assets_config)
            asset_options = {}
            if runtime_config is not None:
                # The generated file replaces any copy of it in the build output.
                asset_options["exclude"] = [runtime_config[0]]
            sources = [aws_s3_deployment.Source.asset(assets_path, **asset_options)]
            if runtime_config is not None:
                sources.append(runtime_config[1])
            deployment_kwargs = {
                "scope": self,
                "id": deployment.build_resource_name("static-website-distribution"),
                "destination_bucket": bucket,
                "sources": sources,
                "memory_limit": int(
                    deployment.config.get("distribution_lambda_memory_limit", 1024)
                ),
            }

            # Add versioning if enabled
            if enable_versioning:
                deployment_kwargs["destination_key_prefix"] = version

            # Add CloudFront invalidation if enabled
            if invalidate_on_deploy and cloudfront_distribution.distribution:
                logger.info(
                    "CloudFront invalidation enabled - deployment will take ~5 minutes"
                )
                deployment_kwargs["distribution"] = cloudfront_distribution.distribution
                deployment_kwargs["distribution_paths"] = ["/*"]
            else:
                logger.info("CloudFront invalidation disabled")

            aws_s3_deployment.BucketDeployment(**deployment_kwargs)
        else:
            logger.info("Skipping asset deployment - using existing bucket content")

        if hosted_zone and cloudfront_distribution.distribution:
            self.__setup_route53_records(
                deployment,
                hosted_zone=hosted_zone,
                aliases=aliases,
                distribution=cloudfront_distribution.distribution,
            )

        # Export SSM parameters if configured
        self.__export_ssm_parameters(
            stack_config=stack_config,
            bucket=bucket,
            cloudfront_distribution=cloudfront_distribution,
        )

    def __runtime_config_source(
        self, assets_config: Optional[Dict[str, Any]]
    ) -> Optional[tuple]:
        """
        A JSON file written next to the site's files at deploy time, for settings a
        single-page app reads when it starts (for example its API address).

        Config (under ``assets``)::

            "runtime_config": {
                "file": "config.json",
                "values": {"mode": "remote"},
                "ssm_values": {"apiBaseUrl": "/my-app/dev/api/api_url"}
            }

        ``values`` are written as they are. ``ssm_values`` are SSM parameter names; each is
        resolved by CloudFormation when the stack is deployed (never during synth), so a
        value exported by another stack can be used once that stack is deployed.

        Returns:
            ``(file name, deployment source)``, or None when not configured.
        """
        config = (assets_config or {}).get("runtime_config")
        if not config:
            return None
        if not isinstance(config, dict):
            raise ValueError("assets.runtime_config must be an object")
        file_name = str(config.get("file") or "config.json").strip().lstrip("/")
        if not file_name or ".." in file_name.split("/"):
            raise ValueError("assets.runtime_config.file must be a file name inside the site")
        values = config.get("values", {})
        ssm_values = config.get("ssm_values", {})
        values = {} if values is None else values
        ssm_values = {} if ssm_values is None else ssm_values
        if not isinstance(values, dict) or not isinstance(ssm_values, dict):
            raise ValueError(
                "assets.runtime_config.values and ssm_values must be objects"
            )
        overlap = set(values) & set(ssm_values)
        if overlap:
            raise ValueError(
                "assets.runtime_config: these keys are in both values and ssm_values: "
                + ", ".join(sorted(overlap))
            )
        data: Dict[str, Any] = dict(values)
        for key, parameter_name in ssm_values.items():
            if not isinstance(parameter_name, str) or not parameter_name.startswith("/"):
                raise ValueError(
                    f"assets.runtime_config.ssm_values.{key} must be an SSM parameter "
                    "name starting with /"
                )
            # A CloudFormation dynamic reference: resolved at deploy time, not at synth.
            data[key] = ssm.StringParameter.value_for_string_parameter(
                self, parameter_name
            )
        return file_name, aws_s3_deployment.Source.json_data(file_name, data)

    def __setup_route53_records(
        self,
        deployment: DeploymentConfig,
        hosted_zone: route53.IHostedZone,
        aliases: List[str],
        distribution: aws_cdk.aws_cloudfront.IDistribution,
    ):
        for alias in aliases:
            route53.ARecord(
                self,
                id=deployment.build_resource_name(f"{alias}-alias"),
                zone=hosted_zone,
                record_name=alias,
                target=route53.RecordTarget.from_alias(
                    aws_cdk.aws_route53_targets.CloudFrontTarget(distribution)
                ),
            )

    def __get_hosted_zone(
        self,
        hosted_zone_id: str,
        hosted_zone_name: str,
        deployment: DeploymentConfig,
        stack_config: Optional[StackConfig] = None,
    ) -> route53.IHostedZone:
        # If an explicit id wasn't provided, try to auto-discover it from SSM
        # using the configured route53 namespace. This produces a deploy-time
        # CloudFormation reference (AWS::SSM::Parameter::Value) rather than a
        # synth-time literal, so it is resolved by CloudFormation at deploy time.
        # Mirrors the api_gateway_stack custom-domain behavior.
        if not hosted_zone_id and stack_config is not None:
            ssm_imports_config = stack_config.ssm_config.get("imports", {})
            route53_ns = ssm_imports_config.get("route53_namespace")
            if route53_ns:
                from aws_cdk import aws_ssm as ssm
                from cdk_factory.utilities.ssm_path_utils import normalize_ssm_path

                ssm_path = normalize_ssm_path(f"/{route53_ns}/hosted-zone-id")
                logger.info(f"Auto-discovering hosted zone ID from SSM: {ssm_path}")
                param = ssm.StringParameter.from_string_parameter_name(
                    self,
                    deployment.build_resource_name("hosted-zone-id-param"),
                    ssm_path,
                )
                hosted_zone_id = param.string_value

        if hosted_zone_id and hosted_zone_name:
            return route53.HostedZone.from_hosted_zone_attributes(
                self,
                deployment.build_resource_name("HostedZone"),
                hosted_zone_id=hosted_zone_id,
                zone_name=hosted_zone_name,
            )
        elif hosted_zone_name:
            # Lookup by name when ID is not available (e.g., greenfield where
            # the backend created the zone but the ID isn't in this config yet).
            return route53.HostedZone.from_lookup(
                self,
                deployment.build_resource_name("HostedZoneLookup"),
                domain_name=hosted_zone_name,
            )
        else:
            raise ValueError(
                "Either hosted_zone_id + hosted_zone_name or hosted_zone_name alone is required"
            )

    def __export_ssm_parameters(
        self,
        stack_config: StackConfig,
        bucket: s3.IBucket,
        cloudfront_distribution: CloudFrontDistributionConstruct,
    ) -> None:
        """
        Export stack outputs to SSM Parameter Store if ssm_exports is configured.

        Args:
            stack_config: Stack configuration containing ssm_exports
            bucket: The S3 bucket
            cloudfront_distribution: The CloudFront distribution construct
        """
        ssm_exports = stack_config.dictionary.get("ssm", {}).get("exports", {})

        if not ssm_exports:
            logger.debug("No SSM exports configured for this stack")
            return

        # Export bucket name if configured
        if "bucket_name" in ssm_exports:
            self.export_ssm_parameter(
                scope=self,
                id="SsmExportBucketName",
                value=bucket.bucket_name,
                parameter_name=ssm_exports["bucket_name"],
                description=f"S3 bucket name for {stack_config.name}",
            )

        if "bucket_arn" in ssm_exports:
            self.export_ssm_parameter(
                scope=self,
                id="SsmExportBucketArn",
                value=bucket.bucket_arn,
                parameter_name=ssm_exports["bucket_arn"],
                description=f"S3 bucket ARN for {stack_config.name}",
            )

        # Export CloudFront domain if configured
        if "cloudfront_domain" in ssm_exports and cloudfront_distribution.distribution:
            self.export_ssm_parameter(
                scope=self,
                id="SsmExportCloudFrontDomain",
                value=cloudfront_distribution.dns_name,
                parameter_name=ssm_exports["cloudfront_domain"],
                description=f"CloudFront domain name for {stack_config.name}",
            )

        # Export CloudFront distribution ID if configured
        if (
            "cloudfront_distribution_id" in ssm_exports
            and cloudfront_distribution.distribution
        ):
            self.export_ssm_parameter(
                scope=self,
                id="SsmExportCloudFrontDistributionId",
                value=cloudfront_distribution.distribution_id,
                parameter_name=ssm_exports["cloudfront_distribution_id"],
                description=f"CloudFront distribution ID for {stack_config.name}",
            )

        # Export DNS alias (first alias) if configured
        if "dns_alias" in ssm_exports and cloudfront_distribution.aliases:
            # Export the first alias (primary domain)
            primary_alias = (
                cloudfront_distribution.aliases[0]
                if isinstance(cloudfront_distribution.aliases, list)
                else cloudfront_distribution.aliases
            )
            self.export_ssm_parameter(
                scope=self,
                id="SsmExportDnsAlias",
                value=primary_alias,
                parameter_name=ssm_exports["dns_alias"],
                description=f"Primary DNS alias for {stack_config.name}",
            )

        logger.info(
            f"Exported {len(ssm_exports)} SSM parameters for stack {stack_config.name}"
        )

    def __get_version_number(self, assets_path: str) -> str:
        """Get version number with fallback chain: version.txt → package.json → default."""
        default_version = "0.0.1.cdk.factory"

        # Primary source: look for a version.txt file
        version_file = os.path.join(Path(assets_path), "version.txt")
        if os.path.exists(version_file):
            with open(version_file, "r", encoding="utf-8") as file:
                version = file.read().strip()
            return version

        # Fallback: traverse parent directories for package.json (up to 10 levels)
        current_dir = Path(assets_path).resolve()
        for _ in range(10):
            parent_dir = current_dir.parent
            if parent_dir == current_dir:
                # Reached filesystem root
                break
            current_dir = parent_dir

            package_json_path = current_dir / "package.json"
            if package_json_path.exists():
                try:
                    with open(package_json_path, "r", encoding="utf-8") as f:
                        package_data = json.loads(f.read())
                except (json.JSONDecodeError, OSError):
                    logger.warning(
                        f"Found package.json at {package_json_path} but failed to parse it. "
                        f"Using default version: {default_version}"
                    )
                    return default_version

                version_value = package_data.get("version")
                if version_value and isinstance(version_value, str):
                    # Validate at least MAJOR.MINOR format
                    if re.match(r"^\d+\.\d+", version_value):
                        logger.info(
                            f"Using version '{version_value}' from {package_json_path}"
                        )
                        return version_value

                # package.json found but version is invalid or missing
                logger.warning(
                    f"Found package.json at {package_json_path} but it does not contain "
                    f"a valid semver version field. Using default version: {default_version}"
                )
                return default_version

        # Nothing found within traversal limit
        logger.warning(
            f"No version.txt found at {version_file} and no package.json with a valid "
            f"version found in parent directories. Using default version: {default_version}"
        )
        return default_version
