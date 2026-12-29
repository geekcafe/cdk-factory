"""
Geek Cafe, LLC
Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

from typing import Any, Dict, List, Optional

import aws_cdk
from aws_cdk import aws_certificatemanager as acm
from aws_cdk import aws_cloudfront as cloudfront
from aws_cdk import aws_iam as iam
from aws_cdk import aws_route53 as route53
from aws_lambda_powertools import Logger

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.constructs.cloudfront.response_headers_behaviors import (
    build_cors_behavior,
    build_custom_headers_behavior,
    build_security_headers_behavior,
)
from cdk_factory.constructs.s3_buckets.s3_bucket_construct import S3BucketConstruct
from cdk_factory.interfaces.istack import IStack
from cdk_factory.stack.stack_module_registry import register_stack
from cdk_factory.workload.workload_factory import WorkloadConfig

logger = Logger(__name__)

# CloudFront certificates must live in us-east-1.
CERTIFICATE_REGION = "us-east-1"

# Key under the bucket that holds the published files of every site.
SITES_KEY_PREFIX = "sites"

SSM_EXPORT_KEYS = (
    "distribution_id",
    "connection_group_id",
    "routing_endpoint",
    "sites_domain",
    "bucket_name",
    "redirect_store_arn",
)

_RESPONSE_HEADERS_POLICIES = {
    "securityheaders": cloudfront.ResponseHeadersPolicy.SECURITY_HEADERS,
}


@register_stack("multi_tenant_site_hosting")
class MultiTenantSiteHostingStack(IStack):
    """
    Shared hosting for many sites: one private bucket with a folder per site, one
    CloudFront multi-tenant distribution, one connection group and a wildcard
    certificate and DNS record for the sites domain.

    The application creates one distribution tenant per site at run time. This
    stack creates no tenants.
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
        config = stack_config.dictionary
        sites_domain = self._required_text(config.get("sites_domain"), "sites_domain")
        dns: Dict[str, Any] = config.get("dns") or {}
        zone_id = self._required_text(dns.get("hosted_zone_id"), "dns.hosted_zone_id")
        zone_name = self._required_text(
            dns.get("hosted_zone_name"), "dns.hosted_zone_name"
        )
        distribution_config: Dict[str, Any] = config.get("distribution") or {}
        tenant_parameter = distribution_config.get("tenant_parameter") or "siteId"
        origin_path = distribution_config.get("origin_path_template") or (
            f"/{SITES_KEY_PREFIX}/{{{{{tenant_parameter}}}}}/public"
        )
        self._require_certificate_region()

        bucket = S3BucketConstruct(
            self,
            id=f"{stack_config.name}-bucket",
            stack_config=stack_config,
            deployment=deployment,
        ).bucket

        hosted_zone = route53.HostedZone.from_hosted_zone_attributes(
            self,
            "SitesHostedZone",
            hosted_zone_id=zone_id,
            zone_name=zone_name,
        )
        certificate = acm.Certificate(
            self,
            "SitesWildcardCertificate",
            domain_name=f"*.{sites_domain}",
            validation=acm.CertificateValidation.from_dns(hosted_zone),
        )

        connection_group = cloudfront.CfnConnectionGroup(
            self,
            "SitesConnectionGroup",
            name=stack_config.name,
            enabled=True,
            ipv6_enabled=True,
        )

        if distribution_config.get("path_redirects", False) and not distribution_config.get(
            "redirect_store", False
        ):
            raise ValueError(
                "multi_tenant_site_hosting: 'distribution.path_redirects' needs "
                "'distribution.redirect_store' to be true"
            )
        redirect_store: Optional[cloudfront.KeyValueStore] = None
        if distribution_config.get("redirect_store", False):
            redirect_store = cloudfront.KeyValueStore(
                self,
                "SitesRedirectStore",
                key_value_store_name=f"{stack_config.name}-redirects",
                comment="Maps a non-primary host name to the primary host name of a site",
            )

        function = self._viewer_request_function(distribution_config, redirect_store)

        distribution = self._distribution(
            stack_config=stack_config,
            distribution_config=distribution_config,
            bucket_domain_name=bucket.bucket_regional_domain_name,
            origin_path=origin_path,
            tenant_parameter=tenant_parameter,
            certificate=certificate,
            function=function,
        )

        bucket.add_to_resource_policy(
            iam.PolicyStatement(
                sid="AllowCloudFrontReadSitesFolder",
                effect=iam.Effect.ALLOW,
                principals=[iam.ServicePrincipal("cloudfront.amazonaws.com")],
                actions=["s3:GetObject"],
                resources=[bucket.arn_for_objects(f"{SITES_KEY_PREFIX}/*")],
                conditions={
                    "StringEquals": {
                        "AWS:SourceArn": self.format_arn(
                            service="cloudfront",
                            region="",
                            resource="distribution",
                            resource_name=distribution.attr_id,
                        )
                    }
                },
            )
        )

        route53.CfnRecordSet(
            self,
            "SitesWildcardRecord",
            hosted_zone_id=zone_id,
            name=f"*.{sites_domain}.",
            type="CNAME",
            ttl="300",
            resource_records=[connection_group.attr_routing_endpoint],
        )

        self._exports(
            stack_config,
            {
                "distribution_id": distribution.attr_id,
                "connection_group_id": connection_group.attr_id,
                "routing_endpoint": connection_group.attr_routing_endpoint,
                "sites_domain": sites_domain,
                "bucket_name": bucket.bucket_name,
                "redirect_store_arn": (
                    redirect_store.key_value_store_arn if redirect_store else None
                ),
            },
        )

    @staticmethod
    def _required_text(value: Any, key: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"multi_tenant_site_hosting: '{key}' is required")
        return value.strip()

    def _require_certificate_region(self) -> None:
        if self.region != CERTIFICATE_REGION:
            raise ValueError(
                "multi_tenant_site_hosting must be deployed in us-east-1 because "
                "CloudFront certificates must be in us-east-1"
            )

    def _viewer_request_function(
        self,
        distribution_config: Dict[str, Any],
        redirect_store: Optional[cloudfront.KeyValueStore],
    ) -> Optional[cloudfront.Function]:
        """Clean URLs and, when a store exists, host redirects."""
        rewrite = distribution_config.get("enable_url_rewrite", True)
        if not rewrite and redirect_store is None:
            return None

        query_code = """
            var query = '';
            var names = Object.keys(request.querystring || {});
            if (names.length > 0) {
                query = '?' + names.map(function (n) {
                    return n + '=' + request.querystring[n].value;
                }).join('&');
            }
"""
        redirect_code = ""
        if redirect_store is not None:
            redirect_code = (
                """
    var host = request.headers.host ? request.headers.host.value : '';
    try {
        var primary = await kvs.get(host);
        if (primary) {"""
                + query_code
                + """            return {
                statusCode: 301,
                statusDescription: 'Moved Permanently',
                headers: { location: { value: 'https://' + primary + request.uri + query } }
            };
        }
    } catch (err) {
        // No entry for this host: serve the request.
    }
"""
            )
            if distribution_config.get("path_redirects", False):
                # Key 'p|<host><path>', value '<status>|<target>'. See docs/stack-modules.md.
                redirect_code += (
                    """    var reqPath = request.uri;
    if (reqPath.length > 0 && reqPath.length <= 200 && reqPath.charAt(0) === '/' && reqPath.indexOf('/media/') !== 0) {
        try {
            var hit = await kvs.get('p|' + host + reqPath);
            var bar = hit ? hit.indexOf('|') : -1;
            var code = bar > 0 ? parseInt(hit.substring(0, bar), 10) : 0;
            var target = bar > 0 ? hit.substring(bar + 1) : '';
            var statusNames = {301: 'Moved Permanently', 302: 'Found', 307: 'Temporary Redirect', 308: 'Permanent Redirect'};
            if (statusNames[code] && (target.charAt(0) === '/' || target.indexOf('https://') === 0) && target.indexOf('//') !== 0 && target.indexOf('\\\\') === -1) {"""
                    + query_code
                    + """                if (target.indexOf('?') !== -1) { query = ''; }
                return {
                    statusCode: code,
                    statusDescription: statusNames[code],
                    headers: { location: { value: target + query } }
                };
            }
        } catch (err) {
            // No entry for this path: serve the request.
        }
    }
"""
                )
        rewrite_code = ""
        if rewrite:
            rewrite_code = """
    var uri = request.uri;
    if (uri.endsWith('/')) {
        request.uri = uri + 'index.html';
    } else if (!uri.includes('.')) {
        request.uri = uri + '/index.html';
    }
"""
        code = (
            "import cf from 'cloudfront';\n"
            "const kvs = cf.kvs();\n"
            "async function handler(event) {\n"
            "    var request = event.request;\n"
            f"{redirect_code}{rewrite_code}"
            "    return request;\n"
            "}\n"
        )
        if redirect_store is None:
            code = code.replace("const kvs = cf.kvs();\n", "").replace(
                "import cf from 'cloudfront';\n", ""
            )
        return cloudfront.Function(
            self,
            "SitesViewerRequestFunction",
            comment=(
                "Clean URLs, host redirects and path redirects for shared site hosting"
                if distribution_config.get("path_redirects", False)
                else "Clean URLs and host redirects for shared site hosting"
            ),
            code=cloudfront.FunctionCode.from_inline(code),
            runtime=cloudfront.FunctionRuntime.JS_2_0,
            key_value_store=redirect_store,
        )

    def _distribution(
        self,
        *,
        stack_config: StackConfig,
        distribution_config: Dict[str, Any],
        bucket_domain_name: str,
        origin_path: str,
        tenant_parameter: str,
        certificate: acm.ICertificate,
        function: Optional[cloudfront.Function],
    ) -> cloudfront.CfnDistribution:
        oac = cloudfront.CfnOriginAccessControl(
            self,
            "SitesOriginAccessControl",
            origin_access_control_config=cloudfront.CfnOriginAccessControl.OriginAccessControlConfigProperty(
                name=f"{stack_config.name}-oac",
                origin_access_control_origin_type="s3",
                signing_behavior="always",
                signing_protocol="sigv4",
                description="Reads the shared sites bucket",
            ),
        )

        origin_id = "sites-bucket"
        behavior: Dict[str, Any] = {
            "target_origin_id": origin_id,
            "viewer_protocol_policy": "redirect-to-https",
            "allowed_methods": ["GET", "HEAD"],
            "cached_methods": ["GET", "HEAD"],
            "compress": True,
            "cache_policy_id": cloudfront.CachePolicy.CACHING_OPTIMIZED.cache_policy_id,
        }
        policy = self._response_headers_policy_id(
            distribution_config.get("response_headers_policy", "SecurityHeaders")
        )
        if policy:
            behavior["response_headers_policy_id"] = policy
        if function is not None:
            behavior["function_associations"] = [
                cloudfront.CfnDistribution.FunctionAssociationProperty(
                    event_type="viewer-request",
                    function_arn=function.function_arn,
                )
            ]

        return cloudfront.CfnDistribution(
            self,
            "SitesDistribution",
            distribution_config=cloudfront.CfnDistribution.DistributionConfigProperty(
                enabled=True,
                comment=distribution_config.get("comment")
                or "Shared hosting for published sites",
                connection_mode="tenant-only",
                default_root_object=distribution_config.get("default_root_object")
                or "index.html",
                http_version="http2and3",
                # No ipv6_enabled, aliases or price_class: CloudFront refuses them on a
                # multi-tenant distribution. The connection group sets IPv6 instead.
                tenant_config=cloudfront.CfnDistribution.TenantConfigProperty(
                    parameter_definitions=[
                        cloudfront.CfnDistribution.ParameterDefinitionProperty(
                            name=tenant_parameter,
                            definition=cloudfront.CfnDistribution.DefinitionProperty(
                                string_schema=cloudfront.CfnDistribution.StringSchemaProperty(
                                    required=True,
                                    comment="Id of the site, used in the origin path",
                                )
                            ),
                        )
                    ]
                ),
                origins=[
                    cloudfront.CfnDistribution.OriginProperty(
                        id=origin_id,
                        domain_name=bucket_domain_name,
                        origin_path=origin_path,
                        origin_access_control_id=oac.attr_id,
                        s3_origin_config=cloudfront.CfnDistribution.S3OriginConfigProperty(
                            origin_access_identity=""
                        ),
                    )
                ],
                default_cache_behavior=cloudfront.CfnDistribution.DefaultCacheBehaviorProperty(
                    **behavior
                ),
                custom_error_responses=self._custom_error_responses(
                    distribution_config.get("custom_error_responses")
                ),
                viewer_certificate=cloudfront.CfnDistribution.ViewerCertificateProperty(
                    acm_certificate_arn=certificate.certificate_arn,
                    ssl_support_method="sni-only",
                    minimum_protocol_version="TLSv1.2_2021",
                ),
            ),
        )

    @staticmethod
    def _custom_error_responses(
        config: Optional[Dict[str, Any]],
    ) -> Optional[List[cloudfront.CfnDistribution.CustomErrorResponseProperty]]:
        """Opt-in error pages. Without ``custom_error_responses`` nothing is set.

        The page path is read from the origin, so it sits inside the tenant's
        origin path (``/sites/<id>/public/404.html``).
        """
        if not config:
            return None
        page_path = config.get("page_path") or "/404.html"
        if not page_path.startswith("/"):
            raise ValueError("distribution.custom_error_responses.page_path must start with '/'")
        codes = config.get("error_codes") or [403, 404]
        return [
            cloudfront.CfnDistribution.CustomErrorResponseProperty(
                error_code=int(code),
                response_code=int(config.get("response_code", 404)),
                response_page_path=page_path,
                error_caching_min_ttl=int(config.get("error_caching_min_ttl", 60)),
            )
            for code in codes
        ]

    def _response_headers_policy_id(self, config: Any) -> Optional[str]:
        """Id of the response headers policy for the default behavior.
        ``config`` is the ``distribution.response_headers_policy`` value:
        - empty: no policy;
        - ``"SecurityHeaders"`` (the default when the key is absent): the
          AWS-managed policy;
        - an object with ``security_headers``, ``custom_headers`` and/or
          ``cors`` blocks: a custom policy created by this stack. The blocks
          have the same shape as ``cloudfront.response_headers_policy`` in the
          generic distribution. A ``content_security_policy`` with
          ``report_only: true`` is sent as ``Content-Security-Policy-Report-Only``.
          ``name`` is optional; omit it to let CloudFormation generate one.
        """
        if not config:
            return None
        if isinstance(config, dict):
            return self._custom_response_headers_policy(config).response_headers_policy_id
        policy = _RESPONSE_HEADERS_POLICIES.get(str(config).replace("_", "").lower())
        if policy is None:
            raise ValueError(
                f"distribution.response_headers_policy '{config}' is not supported. "
                "Use 'SecurityHeaders', a policy object with 'security_headers', "
                "'custom_headers' or 'cors', or leave it empty."
            )
        return policy.response_headers_policy_id

    def _custom_response_headers_policy(
        self, config: Dict[str, Any]
    ) -> cloudfront.ResponseHeadersPolicy:
        unknown = set(config) - {
            "name",
            "comment",
            "cors",
            "security_headers",
            "custom_headers",
        }
        if unknown:
            raise ValueError(
                "distribution.response_headers_policy has unknown keys: "
                f"{', '.join(sorted(unknown))}"
            )
        cors = config.get("cors")
        security = config.get("security_headers")
        custom = config.get("custom_headers")
        if not cors and not security and not custom:
            raise ValueError(
                "distribution.response_headers_policy object needs a "
                "'security_headers', 'custom_headers' or 'cors' block"
            )
        return cloudfront.ResponseHeadersPolicy(
            self,
            "SitesResponseHeadersPolicy",
            response_headers_policy_name=config.get("name"),
            comment=config.get("comment", "Response headers for published sites"),
            cors_behavior=build_cors_behavior(cors) if cors else None,
            security_headers_behavior=build_security_headers_behavior(security),
            custom_headers_behavior=build_custom_headers_behavior(security, custom),
        )

    def _exports(self, stack_config: StackConfig, values: Dict[str, Any]) -> None:
        exports = stack_config.ssm_config.get("exports") or {}
        for key, parameter_name in exports.items():
            if key not in SSM_EXPORT_KEYS:
                raise ValueError(
                    f"Unknown export key '{key}'. Valid keys: {', '.join(SSM_EXPORT_KEYS)}"
                )
            value = values[key]
            if value is None:
                raise ValueError(
                    f"Export '{key}' needs distribution.redirect_store to be true"
                )
            self.export_ssm_parameter(
                scope=self,
                id=f"ssm-export-{key}",
                value=value,
                parameter_name=parameter_name,
                description=f"Site hosting {key}",
            )
