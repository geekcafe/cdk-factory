"""
Lambda Layer Stack Pattern for CDK-Factory
Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

import os
import shutil
import tempfile

import aws_cdk as cdk
from aws_cdk import aws_lambda
from aws_cdk import aws_ssm as ssm
from aws_lambda_powertools import Logger
from constructs import Construct

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.resources.lambda_layer import (
    LambdaLayerConfig,
    LambdaLayersConfig,
)
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.interfaces.istack import IStack
from cdk_factory.stack.stack_module_registry import register_stack
from cdk_factory.utilities.file_operations import FileOperations
from cdk_factory.utilities.lambda_function_utilities import LambdaFunctionUtilities
from cdk_factory.workload.workload_factory import WorkloadConfig

logger = Logger(service="LambdaLayerStack")

# Left out of the layer asset. Bytecode carries build timestamps, which would
# change the asset hash (and publish a new layer version) on every synth, and
# console scripts carry the build host's python path in their shebang.
LAYER_ASSET_EXCLUDES = ["**/__pycache__", "**/*.pyc", "python/bin"]


@register_stack("lambda_layer_library_module")
@register_stack("lambda_layer_stack")
class LambdaLayerStack(IStack):
    """
    Reusable stack that builds Lambda layers from requirements files.

    Many functions that share the same dependencies can reference one layer
    instead of each vendoring its own copy. That keeps every function package
    small and the synthesized cloud assembly (``cdk.out``) under the
    CodePipeline artifact limit.

    Each layer version ARN is written to SSM Parameter Store at
    ``/{namespace}/{layer-name}/arn``. The namespace comes from the stack's
    ``ssm.namespace`` and falls back to ``{workload}/{environment}/lambda-layers``.
    A function references it with ``ssm_layer_arns``, which CloudFormation
    resolves at deploy time, so deploy this stack first.

    Config shape::

        {
            "name": "my-app-dev-lambda-layers",
            "module": "lambda_layer_stack",
            "ssm": {"namespace": "my-app/dev/lambda-layers"},
            "lambda_layers": [
                {
                    "name": "dependencies",
                    "requirements_file": "./src/layers/dependencies/requirements.txt"
                }
            ]
        }
    """

    def __init__(self, scope: Construct, id: str, **kwargs) -> None:
        super().__init__(scope, id, **kwargs)
        self.stack_config: StackConfig | None = None
        self.deployment: DeploymentConfig | None = None
        self.workload: WorkloadConfig | None = None
        self.layers: dict[str, aws_lambda.LayerVersion] = {}

    def build(
        self,
        stack_config: StackConfig,
        deployment: DeploymentConfig,
        workload: WorkloadConfig,
    ) -> None:
        """Build every configured layer and export its ARN."""
        self.stack_config = stack_config
        self.deployment = deployment
        self.workload = workload

        config = LambdaLayersConfig(stack_config.dictionary.get("lambda_layers"))
        if not config.layers:
            logger.warning("🚨 No layers were defined in the lambda_layer_stack config.")
            return

        for layer_config in config.layers:
            if not layer_config.name:
                raise ValueError("A lambda layer config is missing the 'name' field.")
            if layer_config.name in self.layers:
                raise ValueError(f"Lambda layer '{layer_config.name}' is defined twice.")
            self._create_layer(layer_config)

    def ssm_prefix(self) -> str:
        """The SSM path prefix the layer ARNs are written under."""
        ssm_config = self.stack_config.dictionary.get("ssm", {}) if self.stack_config else {}
        namespace = str(ssm_config.get("namespace") or "").strip("/")
        if namespace:
            return f"/{namespace}"
        return (
            f"/{self.deployment.workload_name}/{self.deployment.environment}/lambda-layers"
        )

    def _find_requirements_file(self, layer_config: LambdaLayerConfig) -> str:
        path = layer_config.requirements_file
        if not path:
            raise ValueError(
                f"Lambda layer '{layer_config.name}' is missing 'requirements_file'."
            )
        if os.path.isfile(path):
            return path
        found = FileOperations.find_file(self.workload.paths, path)
        if not found or not os.path.isfile(found):
            raise FileNotFoundError(
                f"Lambda layer '{layer_config.name}': requirements file not found: "
                f"{path} (searched {self.workload.paths})"
            )
        return found

    def _create_layer(self, layer_config: LambdaLayerConfig) -> aws_lambda.LayerVersion:
        requirements_file = self._find_requirements_file(layer_config)

        # A fresh directory per synth, so concurrent or repeated synths can't
        # collide. The asset is copied into cdk.out when the LayerVersion is
        # created, so the build directory can go afterwards.
        temp_dir = os.environ.get("TMPDIR", "/tmp")
        builds_parent = os.path.join(temp_dir, "cdk-factory", "lambda-layers")
        os.makedirs(builds_parent, exist_ok=True)
        layer_root = tempfile.mkdtemp(prefix=f"{layer_config.name}-", dir=builds_parent)

        try:
            utilities = LambdaFunctionUtilities(self.deployment, self.workload)
            layer_target = utilities.install_layer_requirements(
                layer_root=layer_root,
                requirement_files=[requirements_file],
                runtime=layer_config.runtime,
                architecture=layer_config.architecture,
                exclude_packages=layer_config.exclude_packages,
            )
            # CDK rejects an empty asset directory, and SKIP_PIP (tests) installs
            # nothing, so make sure the python/ folder exists.
            os.makedirs(layer_target, exist_ok=True)

            layer = aws_lambda.LayerVersion(
                self,
                f"layer-{layer_config.name}",
                layer_version_name=self.deployment.build_resource_name(layer_config.name),
                description=layer_config.description,
                code=aws_lambda.Code.from_asset(layer_root, exclude=LAYER_ASSET_EXCLUDES),
                compatible_runtimes=[layer_config.runtime],
                compatible_architectures=[layer_config.architecture],
                removal_policy=layer_config.removal_policy,
            )
        finally:
            shutil.rmtree(layer_root, ignore_errors=True)

        self.layers[layer_config.name] = layer
        ssm.StringParameter(
            self,
            f"ssm-layer-{layer_config.name}-arn",
            parameter_name=f"{self.ssm_prefix()}/{layer_config.name}/arn",
            string_value=layer.layer_version_arn,
            description=f"Lambda layer version ARN for {layer_config.name}",
        )
        cdk.CfnOutput(
            self,
            f"layer-{layer_config.name}-arn",
            value=layer.layer_version_arn,
            description=f"Lambda layer version ARN for {layer_config.name}",
        )
        return layer
