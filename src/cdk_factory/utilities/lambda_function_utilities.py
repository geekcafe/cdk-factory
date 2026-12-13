"""
Geek Cafe, LLC
Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Mapping, Sequence, List, cast

from aws_cdk import aws_iam as iam, RemovalPolicy
from aws_cdk import aws_lambda, aws_logs as logs
from aws_lambda_powertools import Logger
from constructs import Construct
from cdk_factory.configurations.deployment import DeploymentConfig as Deployment
from cdk_factory.utilities.file_operations import FileOperations
from cdk_factory.configurations.resources.lambda_function import (
    LambdaFunctionConfig,
)
from cdk_factory.configurations.pipeline import PipelineConfig
from cdk_factory.configurations.workload import WorkloadConfig as Workload
from cdk_factory.utilities.lambda_pip_platform import (
    resolve_pip_target_platform,
)

logger = Logger(__name__)


# Packages the AWS Lambda Python runtime already provides. Bundling them into
# every function zip is pure waste (botocore alone carries ~2000 data files) and
# is the primary driver of oversized synth artifacts. Pruned from the install
# target after pip runs. Generic/overridable — not tied to any single app.
DEFAULT_RUNTIME_PROVIDED_PACKAGES: tuple[str, ...] = ("boto3", "botocore")


_RETENTION_BY_DAYS = {
    1: logs.RetentionDays.ONE_DAY,
    3: logs.RetentionDays.THREE_DAYS,
    5: logs.RetentionDays.FIVE_DAYS,
    7: logs.RetentionDays.ONE_WEEK,
    14: logs.RetentionDays.TWO_WEEKS,
    30: logs.RetentionDays.ONE_MONTH,
    60: logs.RetentionDays.TWO_MONTHS,
    90: logs.RetentionDays.THREE_MONTHS,
    120: logs.RetentionDays.FOUR_MONTHS,
    150: logs.RetentionDays.FIVE_MONTHS,
    180: logs.RetentionDays.SIX_MONTHS,
    365: logs.RetentionDays.ONE_YEAR,
    400: logs.RetentionDays.THIRTEEN_MONTHS,
    545: logs.RetentionDays.EIGHTEEN_MONTHS,
    731: logs.RetentionDays.TWO_YEARS,
    1096: logs.RetentionDays.THREE_YEARS,
    1827: logs.RetentionDays.FIVE_YEARS,
    2192: logs.RetentionDays.SIX_YEARS,
    2557: logs.RetentionDays.SEVEN_YEARS,
    2922: logs.RetentionDays.EIGHT_YEARS,
    3288: logs.RetentionDays.NINE_YEARS,
    3653: logs.RetentionDays.TEN_YEARS,
}

class LambdaFunctionUtilities:
    """
    Lambda wrapper
    """

    def __init__(self, deployment: Deployment, workload: Workload) -> None:
        self.deployment: Deployment = deployment
        self.workload: Workload = workload

    def create(
        self,
        scope: Construct,
        id: str,  # pylint: disable=redefined-builtin
        lambda_config: LambdaFunctionConfig,
        *,
        layers: List[aws_lambda.ILayerVersion] | None = None,
        requirements_files: List[str] | None = None,
        environment: Mapping[str, str] | None = None,
        role: iam.Role | None = None,
    ) -> aws_lambda.Function:
        """_summary_

        Args:
            scope (Construct): _description_
            id (str): _description_
            lambda_config (LambdaFunctionConfig): A lambda configuration object
            layers (Sequence[str], optional): List of Lambda Layers. Defaults to None.
            requirements_files (Sequence[str], optional): List of Requirements files. Defaults to None.
            role (iam.Role, optional): The IAM Role for the Lambda Function. Defaults to None.


        Raises:
            FileNotFoundError: _description_
            FileNotFoundError: _description_
            FileNotFoundError: _description_

        Returns:
            aws_lambda.Function: _description_
        """

        project_root = Path(__file__).parents[3]
        paths = self.workload.paths

        if len(self.workload.paths) == 0:
            print("‼️ No workload paths defined, using project root only.")
            paths = [str(project_root)]
        # find the lambda code path

        relative_path = lambda_config.src

        if not os.path.exists(relative_path):
            relative_path = FileOperations.find_directory(paths, relative_path)
            if relative_path is None or not os.path.exists(relative_path):
                print(f"❌ Lambda code path does not exist: {relative_path}")
                print(f"\t 👉 Searched Paths: {paths}")
                print(f"\t 👉 Project Root: {project_root}")
                print(f"\t 👉 Lambda Directory {lambda_config.src}")
                print(f"\t 👉 Lambda Files {lambda_config.handler}")
                raise FileNotFoundError(
                    f"Lambda code path does not exist: {relative_path}"
                )

        lambda_directory = relative_path.replace(f"/{lambda_config.handler}", "")

        # get os temp directory for building the lambda package
        temp_dir = os.environ.get("TMPDIR", "/tmp")
        if not os.path.exists(temp_dir):
            temp_dir = "/tmp"

        # Per-invocation unique build dir (hermetic). The old fixed path keyed
        # only on lambda_config.name was shared across every synth of that name,
        # so concurrent/consecutive builds (or a stale/half-cleaned dir, or
        # leftover __pycache__) collided at the rmtree/copytree step and raised a
        # non-deterministic OSError. mkdtemp atomically creates a guaranteed-
        # unique, empty dir at the OS level (no randomized builtin-hash suffix,
        # no path races). The stable parent is kept for discoverability and so
        # leftovers have one sweep point.
        builds_parent = os.path.join(temp_dir, "cdk-factory", "lambda-builds")
        os.makedirs(builds_parent, exist_ok=True)
        output_dir = tempfile.mkdtemp(
            prefix=f"{lambda_config.name}-", dir=builds_parent
        )

        # Build + zip the asset into the per-invocation dir, then best-effort
        # clean up the build dir so repeated runs don't accumulate temp dirs.
        # The zip is a SIBLING of output_dir (f"{output_dir}.zip"), not inside
        # it, so removing output_dir does not remove the asset zip that
        # from_asset(zip_file) consumes below. Cleanup is best-effort
        # (ignore_errors=True) and must never break the build.
        try:
            self.__validate_directories(
                output_dir=output_dir, lambda_directory=lambda_directory
            )

            self.__requirements(
                scope=scope,
                id=id,
                layers=layers,
                include_power_tools_layer=lambda_config.include_power_tools_layer,
                requirements_files=requirements_files,
                dependencies_to_layer=lambda_config.dependencies_to_layer,
                lambda_directory=lambda_directory,
                handler=lambda_config.handler,
                output_dir=output_dir,
                runtime=lambda_config.runtime,
                architecture=lambda_config.architecture,
                exclude_packages=lambda_config.exclude_packages,
            )
            zip_file = FileOperations.zip_directory(
                output_dir, exclude_list=["__pycache__"]
            )
        finally:
            shutil.rmtree(output_dir, ignore_errors=True)

        function_name = None
        description = lambda_config.description
        if not function_name:
            function_name = id
            print(f"👉function name is using the id = {id}")

        if description:
            description = f"{description}"

        description = f"{lambda_config.name} - {description}"

        if description and len(description) > 256:
            length = len(description)
            description = f"{description[:253]}..."
            logger.warning(
                {
                    "function_name": function_name,
                    "path": lambda_directory,
                    "message": (
                        "The description is longer than 256 characters which includes "
                        "the function name as part of the description (automatically added). "
                        "It's been automatically truncated to 253 characters and an ellipse (...) "
                        "to indicate more information was present."
                    ),
                    "length": length,
                }
            )

        log_name = f"{function_name or id}-log"

        log_group = logs.LogGroup(
            scope=scope,
            id=f"{id}-log-group",
            # adding a -log to it since they were originally autocreated
            # log_group_name=f"/aws/lambda/{log_name}",
            retention=self._log_retention(lambda_config),
            # todo: get from config
            removal_policy=RemovalPolicy.RETAIN,
        )

        # let the system create the function name
        # yes, they are ugly names but you less likely to have a deployment conflict
        # setting none to be safe, even though it's commented out below
        # function_name = None
        if lambda_config.auto_name:
            function_name = None

        lambda_function = aws_lambda.Function(
            scope=scope,
            id=id,
            function_name=function_name,
            handler=lambda_config.handler,
            code=aws_lambda.Code.from_asset(zip_file),
            description=description,
            runtime=lambda_config.runtime,
            layers=layers,
            environment=environment,
            role=self.__get_role_without_policy_updates(role),
            insights_version=lambda_config.insights_version,
            architecture=lambda_config.architecture,
            memory_size=lambda_config.memory_size,
            ephemeral_storage_size=lambda_config.ephemeral_storage_size,
            timeout=lambda_config.timeout,
            tracing=lambda_config.tracing,
            log_group=log_group,
            reserved_concurrent_executions=lambda_config.reserved_concurrent_executions,
        )

        # not sure if we need to do this or if setting the log_group about will take care of it
        log_group.grant_write(lambda_function)

        return lambda_function

    def _log_retention(self, lambda_config: LambdaFunctionConfig) -> logs.RetentionDays:
        """Retention for a function's log group.

        Order: the function's ``log_retention_days``, then the deployment's
        ``lambda_log_retention_days``, then 30 days (the long-standing default).
        """
        days = lambda_config.log_retention_days
        if days is None:
            value = (self.deployment.config or {}).get("lambda_log_retention_days")
            days = int(value) if value not in (None, "") else 30
        retention = _RETENTION_BY_DAYS.get(days)
        if retention is None:
            raise ValueError(
                f"Log retention of {days} days is not supported by CloudWatch "
                f"Logs. Use one of: {sorted(_RETENTION_BY_DAYS)}"
            )
        return retention

    def __get_role_without_policy_updates(
        self, role: iam.Role | None
    ) -> iam.IRole | None:

        if not role:
            return None

        return role.without_policy_updates()

    def _remove_profile_from_command(self, command: str) -> str:
        """Remove --profile and its value from a command string."""
        import re

        # Remove --profile followed by any non-space characters
        return re.sub(r"\s*--profile\s+\S+", "", command).strip()

    @staticmethod
    def _build_pip_install_command(
        requirement_file: str,
        target_dir: str,
        python_version: str,
        platform_tag: str,
        *,
        only_binary: bool = True,
    ) -> List[str]:
        """Build a cross-platform pip install command targeting the Lambda runtime.

        Native wheels are fetched for the Linux runtime (manylinux) and the
        configured python version, regardless of the build host OS/python, so
        the packaged ``.so`` files are Linux-correct and deterministic.

        When ``only_binary`` is True the resolve is restricted to wheels
        (``--only-binary=:all:``). The caller retries with ``only_binary=False``
        for requirements that have no manylinux wheel (sdist-only packages).
        """
        command = [
            "pip",
            "install",
            "-r",
            requirement_file,
            "--target",
            target_dir,
            "--platform",
            platform_tag,
            "--implementation",
            "cp",
            "--python-version",
            python_version,
            "--upgrade",
        ]
        if only_binary:
            command += ["--only-binary=:all:"]
        return command

    def _run_pip_install(self, command: List[str]) -> None:
        """Execute a pip install command.

        Single seam for the actual ``subprocess.check_call`` so tests can
        monkeypatch it to capture argv without a live install. Honors
        ``SKIP_PIP`` so no install happens when the env var is set.
        """
        if os.environ.get("SKIP_PIP"):
            logger.info(
                {"message": "SKIP_PIP set; skipping pip install", "command": command}
            )
            return
        subprocess.check_call(command)

    def _pip_install_requirement(
        self,
        requirement_file: str,
        target_dir: str,
        python_version: str,
        platform_tag: str,
    ) -> None:
        """Install a single requirements file cross-platform with sdist fallback.

        Tries a strict wheel-only resolve first (correct Linux natives). If that
        fails because a required package has no manylinux wheel, retries that
        file allowing sdists while keeping the Linux platform/python target, and
        logs a warning naming the file.
        """
        strict_command = self._build_pip_install_command(
            requirement_file,
            target_dir,
            python_version,
            platform_tag,
            only_binary=True,
        )
        try:
            self._run_pip_install(strict_command)
        except subprocess.CalledProcessError as e:
            logger.warning(
                {
                    "requirements": requirement_file,
                    "message": (
                        "Wheel-only (--only-binary=:all:) install failed; retrying "
                        "with sdists allowed. A package in this file likely has no "
                        "manylinux wheel. Native extensions in sdist-only packages "
                        "may not build for the target Lambda platform."
                    ),
                    "error": str(e),
                }
            )
            relaxed_command = self._build_pip_install_command(
                requirement_file,
                target_dir,
                python_version,
                platform_tag,
                only_binary=False,
            )
            self._run_pip_install(relaxed_command)

    @staticmethod
    def _prune_runtime_provided_packages(
        target_dir: str, exclude_packages: Sequence[str]
    ) -> None:
        """Delete runtime-provided packages from an install target dir.

        Removes each named top-level package directory and its matching
        ``*.dist-info`` / ``*.egg-info`` metadata. Idempotent and path-safe:
        only direct children of ``target_dir`` are removed.
        """
        if not exclude_packages or not os.path.isdir(target_dir):
            return

        for package in exclude_packages:
            if not package:
                continue
            # Remove the package directory itself.
            package_dir = os.path.join(target_dir, package)
            if os.path.isdir(package_dir):
                logger.info(
                    {
                        "message": "Pruning runtime-provided package from lambda bundle",
                        "package": package,
                        "path": package_dir,
                    }
                )
                shutil.rmtree(package_dir, ignore_errors=True)

            # Remove matching dist-info / egg-info metadata (direct children only).
            normalized_package = package.lower().replace("_", "-")
            for entry in os.listdir(target_dir):
                if not (entry.endswith(".dist-info") or entry.endswith(".egg-info")):
                    continue
                # dist-info dirs are named "<package>-<version>.dist-info".
                normalized_entry = entry.split("-", 1)[0].lower().replace("_", "-")
                if normalized_entry == normalized_package:
                    meta_path = os.path.join(target_dir, entry)
                    if os.path.isdir(meta_path):
                        shutil.rmtree(meta_path, ignore_errors=True)

    def install_layer_requirements(
        self,
        layer_root: str,
        requirement_files: Sequence[str],
        runtime: aws_lambda.Runtime | None = None,
        architecture: aws_lambda.Architecture | None = None,
        exclude_packages: Sequence[str] | None = None,
    ) -> str:
        """Install requirements into ``<layer_root>/python``, the layout Lambda expects.

        Fetches Linux wheels for the runtime and architecture (so native ``.so``
        files work on Lambda whatever the build host is), runs any CodeArtifact
        logins first, then prunes the packages the runtime already provides.

        Args:
            layer_root: Directory that becomes the layer's root.
            requirement_files: The requirements files to install.
            runtime: Lambda runtime. Defaults to Python 3.12.
            architecture: Lambda architecture. Defaults to x86_64.
            exclude_packages: Packages to prune after install. ``None`` prunes
                boto3 and botocore; an empty list prunes nothing.

        Returns:
            The ``python`` directory the packages were installed into.

        Examples:
            >>> utils.install_layer_requirements("/tmp/layer", ["requirements.txt"])
            '/tmp/layer/python'
        """
        effective_runtime = runtime or aws_lambda.Runtime.PYTHON_3_12
        effective_architecture = architecture or aws_lambda.Architecture.X86_64
        python_version, platform_tag = resolve_pip_target_platform(
            effective_runtime, effective_architecture
        )
        prune_packages = (
            exclude_packages
            if exclude_packages is not None
            else DEFAULT_RUNTIME_PROVIDED_PACKAGES
        )
        layer_target = os.path.join(layer_root, "python")

        # Pip creates the target directory if it does not exist.
        for file in requirement_files:
            pipeline_config: PipelineConfig = PipelineConfig(
                self.deployment.pipeline, self.deployment.workload
            )
            for login in pipeline_config.code_artifact_logins():
                try:
                    logger.info(f"Executing CodeArtifact login: {login}")
                    subprocess.check_call(login.split())
                except subprocess.CalledProcessError as e:
                    # Continue with other logins or the pip install.
                    logger.warning(f"CodeArtifact login failed (continuing): {e}")
            self._pip_install_requirement(
                requirement_file=file,
                target_dir=layer_target,
                python_version=python_version,
                platform_tag=platform_tag,
            )

        self._prune_runtime_provided_packages(layer_target, prune_packages)
        return layer_target

    # NOTE: This layer build dir is intentionally NOT made per-invocation unique
    # like the asset build dir in create(). It lives under the project root at
    # ".lambda_dependencies/<lambda_relative_directory>" (keyed on the lambda
    # relative directory, not a shared TMPDIR name leaf), and is only reached
    # when dependencies_to_layer=true (default is false). It is a separate code
    # path from the asset build dir the hermeticity fix targets and is not
    # exercised by the flaky notifier tests, so it is left unchanged here.
    def create_dependencies_layer(
        self,
        scope: Construct,
        lambda_directory: str,
        function_name: str,
        requirement_files: Sequence[str],
        runtime: aws_lambda.Runtime | None = None,
        architecture: aws_lambda.Architecture | None = None,
        exclude_packages: Sequence[str] | None = None,
    ) -> aws_lambda.LayerVersion | None:
        """
        Creates a lambda layer for the dependencies
        Args:
            lambda_directory (str): directory where the lambda layer is.  It's expecting a requirements.txt file
            function_name (str): the function name, which is used as part of the lambda layer name

        Returns:
            aws_lambda.LayerVersion: The Lambda Layer
        """

        if not requirement_files:
            return None

        for file in requirement_files:
            if not os.path.exists(file):
                raise FileNotFoundError(
                    f"Lambda Layer Build Failure. Failed to find requirements file {file}."
                )
        project_root = Path(__file__).parents[3]
        lambda_relative_directory = lambda_directory.replace(
            str(project_root), ""
        ).removeprefix("/")

        output_dir = os.path.join(
            str(project_root), ".lambda_dependencies", lambda_relative_directory
        )

        if os.path.exists(output_dir):
            shutil.rmtree(output_dir)
        if not os.path.exists(output_dir):
            os.makedirs(output_dir, exist_ok=True)

        self.install_layer_requirements(
            layer_root=output_dir,
            requirement_files=requirement_files,
            runtime=runtime,
            architecture=architecture,
            exclude_packages=exclude_packages,
        )

        # make sure we have some files in the output dir
        if os.path.exists(f"{output_dir}/python"):
            files = os.listdir(output_dir)
            if len(files) > 1:  # account for the /python directory
                print(f"creating lambda layer for: {function_name}-dependencies")
                return aws_lambda.LayerVersion(
                    scope=scope,
                    id=f"{function_name}-dependencies",
                    code=aws_lambda.Code.from_asset(output_dir),
                )
            else:
                print(
                    f"skipping lambda layer for: {function_name}-dependencies.  No output for the requirements file."
                )
        return None

    def __validate_directories(self, output_dir: str, lambda_directory: str) -> None:
        print(f"output dir: {output_dir}")
        if os.path.exists(output_dir):
            shutil.rmtree(output_dir)

        if not os.path.exists(output_dir):
            print(f"making output dir: {output_dir}")
            os.makedirs(output_dir, exist_ok=True)

        if not os.path.exists(output_dir):
            raise FileNotFoundError(f"directory not found: {output_dir}")

        if not os.path.exists(lambda_directory):
            raise FileNotFoundError(f"directory not found: {lambda_directory}")

        # Copy lambda directory, excluding __pycache__ and other build artifacts
        def ignore_patterns(directory, files):
            """Ignore __pycache__, .pyc files, and other build artifacts"""
            return [
                f
                for f in files
                if f == "__pycache__"
                or f.endswith(".pyc")
                or f.endswith(".pyo")
                or f == ".pytest_cache"
                or f == ".mypy_cache"
                or f == "__pycache__"
            ]

        shutil.copytree(
            lambda_directory, output_dir, dirs_exist_ok=True, ignore=ignore_patterns
        )

    def __requirements(
        self,
        scope: Construct,
        id: str,  # pylint: disable=w0622
        layers: List[aws_lambda.ILayerVersion] | None,
        include_power_tools_layer: bool,
        requirements_files: List[str] | None,
        dependencies_to_layer: bool,
        lambda_directory: str,
        handler: str,
        output_dir: str,
        runtime: aws_lambda.Runtime | None = None,
        architecture: aws_lambda.Architecture | None = None,
        exclude_packages: Sequence[str] | None = None,
    ):
        logger.info("checking requirements")
        if include_power_tools_layer:
            if not layers:
                layers = []

            logger.info("adding power tools")
            # arn = self.deployment.workload.devops.lambda_layers.power_tools_arn
            # TODO: add to configs
            arn = f"arn:aws:lambda:{self.deployment.region}:017000801446:layer:AWSLambdaPowertoolsPythonV2:62"

            if arn:
                arn = arn.replace("us-east-1", self.deployment.region)
                if "{aws_region}" in arn:
                    arn = arn.replace("{aws_region}", self.deployment.region)
                deployment_resource_name = self.deployment.build_resource_name(
                    "power-tools-Layer"
                )
                layer_id = f"{id}-{deployment_resource_name}"

                layers.append(
                    aws_lambda.LayerVersion.from_layer_version_arn(
                        scope=scope,
                        id=layer_id,
                        layer_version_arn=arn,
                    )
                )

        if not requirements_files:
            # look for a requirements.txt file
            req_file = os.path.join(lambda_directory, "requirements.txt")
            if os.path.exists(req_file):
                requirements_files = [req_file]

        # dependencies as layers or directly added
        if (
            requirements_files
            and dependencies_to_layer
            and (not layers or len(layers) < 5)
        ):
            logger.info("adding requirements as a lambda layer")
            dependency_layer = self.create_dependencies_layer(
                scope=scope,
                lambda_directory=lambda_directory,
                function_name=handler,
                requirement_files=requirements_files,
                runtime=runtime,
                architecture=architecture,
                exclude_packages=exclude_packages,
            )
            if not layers:
                layers = []
            if dependency_layer:
                layers.append(dependency_layer)
        elif requirements_files:
            logger.info("installing requirements directly into the lambda package area")

            # Derive Linux-correct pip target platform from the configured runtime.
            effective_runtime = runtime or aws_lambda.Runtime.PYTHON_3_12
            effective_architecture = architecture or aws_lambda.Architecture.X86_64
            python_version, platform_tag = resolve_pip_target_platform(
                effective_runtime, effective_architecture
            )
            prune_packages = (
                exclude_packages
                if exclude_packages is not None
                else DEFAULT_RUNTIME_PROVIDED_PACKAGES
            )

            for requirement in requirements_files:
                if os.path.exists(requirement):
                    pipelineConfig: PipelineConfig = PipelineConfig(
                        self.deployment.pipeline, self.deployment.workload
                    )
                    logins = pipelineConfig.code_artifact_logins()

                    for login in logins:
                        commands = login.split()
                        try:
                            logger.info(f"Executing CodeArtifact login: {login}")
                            subprocess.check_call(commands)
                        except subprocess.CalledProcessError as e:
                            logger.warning(
                                f"CodeArtifact login failed (continuing): {e}"
                            )
                            # Continue with other logins or pip install

                    # Cross-platform install: fetch Linux (manylinux) wheels for
                    # the configured runtime/arch so native .so files are correct
                    # regardless of the build host OS/python.
                    self._pip_install_requirement(
                        requirement_file=requirement,
                        target_dir=output_dir,
                        python_version=python_version,
                        platform_tag=platform_tag,
                    )
                else:
                    logger.warning(
                        {
                            "lambda": f"{handler}",
                            "path": lambda_directory,
                            "requirements": requirement,
                            "message": "a requirement file was attached but could not be found.",
                        }
                    )

            # Prune runtime-provided packages (boto3/botocore) from the bundle.
            self._prune_runtime_provided_packages(output_dir, prune_packages)
