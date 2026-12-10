"""
Geek Cafe, LLC
Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""

from typing import List

from aws_cdk import RemovalPolicy, aws_lambda

from cdk_factory.configurations.resources.resource_mapping import ResourceMapping


class LambdaLayerConfig:
    """
    One Lambda layer built from a requirements file.

    Supported config shape::

        {
            "name": "dependencies",
            "description": "Python packages shared by the API functions",
            "requirements_file": "./src/layers/dependencies/requirements.txt",
            "runtime": "python3.12",
            "architecture": "x86_64",
            "exclude_packages": ["boto3", "botocore"],
            "removal_policy": "retain"
        }

    ``exclude_packages`` defaults to boto3 and botocore (the runtime provides
    them); an empty list prunes nothing. ``removal_policy`` defaults to
    ``retain`` so a function in a later stage can still roll back to the
    version it used before.
    """

    def __init__(self, config: dict) -> None:
        self.__config: dict = config or {}

    @property
    def name(self) -> str:
        """Logical layer name (the deployment's resource-name rules apply)."""
        return str(self.__config.get("name", "")).strip()

    @property
    def description(self) -> str | None:
        """Layer description."""
        return self.__config.get("description")

    @property
    def requirements_file(self) -> str:
        """Path to the requirements file, relative to the workload paths."""
        return str(self.__config.get("requirements_file", "")).strip()

    @property
    def runtime(self) -> aws_lambda.Runtime:
        """The runtime the packages are built for (and the layer allows)."""
        value = self.__config.get("runtime")
        if not value:
            return aws_lambda.Runtime.PYTHON_3_12
        runtime = ResourceMapping.get_runtime(str(value))
        if runtime is None:
            raise ValueError(f"Lambda layer '{self.name}': unsupported runtime '{value}'.")
        return runtime

    @property
    def architecture(self) -> aws_lambda.Architecture:
        """The architecture the packages are built for (and the layer allows)."""
        value = self.__config.get("architecture")
        if not value:
            return aws_lambda.Architecture.X86_64
        architecture = ResourceMapping.get_architecture(str(value))
        if architecture is None:
            raise ValueError(
                f"Lambda layer '{self.name}': unsupported architecture '{value}'."
            )
        return architecture

    @property
    def exclude_packages(self) -> List[str] | None:
        """Packages pruned after install. ``None`` means boto3 and botocore."""
        value = self.__config.get("exclude_packages")
        if value is None:
            return None
        if not isinstance(value, list):
            raise ValueError(
                f"Lambda layer '{self.name}': 'exclude_packages' must be a list."
            )
        return value

    @property
    def removal_policy(self) -> RemovalPolicy:
        """What happens to a layer version CloudFormation replaces."""
        value = str(self.__config.get("removal_policy", "retain")).lower()
        if value == "retain":
            return RemovalPolicy.RETAIN
        if value == "destroy":
            return RemovalPolicy.DESTROY
        raise ValueError(
            f"Lambda layer '{self.name}': 'removal_policy' must be 'retain' or 'destroy'."
        )


class LambdaLayersConfig:
    """The ``lambda_layers`` list of a ``lambda_layer_stack`` config."""

    def __init__(self, config: list | None) -> None:
        self.layers: List[LambdaLayerConfig] = [
            LambdaLayerConfig(item) for item in (config or []) if isinstance(item, dict)
        ]
