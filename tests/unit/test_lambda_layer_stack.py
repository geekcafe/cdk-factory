"""
Unit tests for the Lambda layer stack, via real CDK synthesis.

pip is replaced by a stand-in that writes a few files into the install target,
so the tests run offline and can check what ends up in the layer asset.
"""

import os
from pathlib import Path

import pytest
from aws_cdk import App, Environment
from aws_cdk.assertions import Template

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.configurations.workload import WorkloadConfig
from cdk_factory.stack_library.lambda_layers.lambda_layer_stack import LambdaLayerStack
from cdk_factory.utilities.lambda_function_utilities import LambdaFunctionUtilities

WORKLOAD = {
    "name": "test-workload",
    "description": "Layer stack tests",
    "devops": {"account": "123456789012", "region": "us-east-1"},
}
DEPLOYMENT = {
    "name": "test-deployment",
    "account": "123456789012",
    "region": "us-east-1",
    "environment": "test",
}


@pytest.fixture
def requirements_file(tmp_path: Path) -> str:
    path = tmp_path / "requirements.txt"
    path.write_text("example-package\n")
    return str(path)


@pytest.fixture
def fake_pip(monkeypatch):
    """Record pip commands and write a package, boto3 and bytecode into the target."""
    commands = []

    def run(self, command):
        commands.append(command)
        target = Path(command[command.index("--target") + 1])
        (target / "example_package" / "__pycache__").mkdir(parents=True, exist_ok=True)
        (target / "example_package" / "__init__.py").write_text("VALUE = 1\n")
        (target / "example_package" / "__pycache__" / "x.cpython-312.pyc").write_bytes(
            os.urandom(16)
        )
        (target / "boto3").mkdir(exist_ok=True)
        (target / "boto3" / "__init__.py").write_text("")
        (target / "bin").mkdir(exist_ok=True)
        (target / "bin" / "tool").write_text("#!/some/host/python\n")

    monkeypatch.delenv("SKIP_PIP", raising=False)
    monkeypatch.setattr(LambdaFunctionUtilities, "_run_pip_install", run)
    return commands


def synth(layers, ssm=None, outdir=None):
    app = App(outdir=outdir) if outdir else App()
    stack_dict = {"name": "test-layers", "enabled": True, "lambda_layers": layers}
    if ssm is not None:
        stack_dict["ssm"] = ssm
    stack = LambdaLayerStack(
        app, "test-layers", env=Environment(account="123456789012", region="us-east-1")
    )
    stack.build(
        StackConfig(stack=stack_dict, workload=WORKLOAD),
        DeploymentConfig(workload=WORKLOAD, deployment=DEPLOYMENT),
        WorkloadConfig(config=WORKLOAD),
    )
    return app, stack


def layer_asset_dir(app: App) -> Path:
    assembly = app.synth()
    dirs = [
        d for d in Path(assembly.directory).iterdir() if d.name.startswith("asset.")
    ]
    assert len(dirs) == 1, dirs
    return dirs[0]


def test_builds_layer_for_runtime_and_architecture(requirements_file, fake_pip):
    _, stack = synth(
        [
            {
                "name": "dependencies",
                "description": "Shared packages",
                "requirements_file": requirements_file,
                "architecture": "arm64",
            }
        ]
    )
    template = Template.from_stack(stack)

    template.resource_count_is("AWS::Lambda::LayerVersion", 1)
    template.has_resource(
        "AWS::Lambda::LayerVersion",
        {
            "Properties": {
                "CompatibleRuntimes": ["python3.12"],
                "CompatibleArchitectures": ["arm64"],
                "Description": "Shared packages",
            },
            # A later stage's functions may still need the previous version.
            "DeletionPolicy": "Retain",
            "UpdateReplacePolicy": "Retain",
        },
    )
    command = fake_pip[0]
    assert command[command.index("--platform") + 1] == "manylinux2014_aarch64"
    assert command[command.index("--python-version") + 1] == "3.12"
    assert command[command.index("-r") + 1] == requirements_file


def test_exports_arn_to_default_ssm_path(requirements_file, fake_pip):
    _, stack = synth([{"name": "dependencies", "requirements_file": requirements_file}])
    template = Template.from_stack(stack)

    params = template.find_resources("AWS::SSM::Parameter")
    names = [p["Properties"]["Name"] for p in params.values()]
    assert names == ["/test-workload/test/lambda-layers/dependencies/arn"]
    value = next(iter(params.values()))["Properties"]["Value"]
    assert "Ref" in value


def test_exports_arn_to_configured_namespace(requirements_file, fake_pip):
    _, stack = synth(
        [{"name": "dependencies", "requirements_file": requirements_file}],
        ssm={"namespace": "/my-app/dev/layers/"},
    )
    params = Template.from_stack(stack).find_resources("AWS::SSM::Parameter")
    names = [p["Properties"]["Name"] for p in params.values()]
    assert names == ["/my-app/dev/layers/dependencies/arn"]


def test_asset_holds_packages_without_runtime_packages_or_bytecode(
    requirements_file, fake_pip
):
    app, _ = synth([{"name": "dependencies", "requirements_file": requirements_file}])
    asset = layer_asset_dir(app)

    assert (asset / "python" / "example_package" / "__init__.py").is_file()
    assert not (asset / "python" / "boto3").exists()
    assert not (asset / "python" / "example_package" / "__pycache__").exists()
    assert not (asset / "python" / "bin").exists()


def test_asset_hash_is_stable_across_synths(requirements_file, fake_pip, tmp_path):
    """Bytecode differs on every install; the asset (and so the version) must not."""
    first, _ = synth(
        [{"name": "dependencies", "requirements_file": requirements_file}],
        outdir=str(tmp_path / "one"),
    )
    second, _ = synth(
        [{"name": "dependencies", "requirements_file": requirements_file}],
        outdir=str(tmp_path / "two"),
    )
    assert layer_asset_dir(first).name == layer_asset_dir(second).name


def test_empty_exclude_list_keeps_runtime_packages(requirements_file, fake_pip):
    app, _ = synth(
        [
            {
                "name": "dependencies",
                "requirements_file": requirements_file,
                "exclude_packages": [],
            }
        ]
    )
    assert (layer_asset_dir(app) / "python" / "boto3").is_dir()


def test_missing_requirements_file_fails(tmp_path, fake_pip):
    with pytest.raises(FileNotFoundError):
        synth(
            [{"name": "dependencies", "requirements_file": str(tmp_path / "nope.txt")}]
        )


def test_duplicate_layer_name_fails(requirements_file, fake_pip):
    layer = {"name": "dependencies", "requirements_file": requirements_file}
    with pytest.raises(ValueError, match="defined twice"):
        synth([layer, dict(layer)])


def test_unknown_removal_policy_fails(requirements_file, fake_pip):
    with pytest.raises(ValueError, match="removal_policy"):
        synth(
            [
                {
                    "name": "dependencies",
                    "requirements_file": requirements_file,
                    "removal_policy": "snapshot",
                }
            ]
        )


def test_no_layers_builds_nothing():
    _, stack = synth([])
    Template.from_stack(stack).resource_count_is("AWS::Lambda::LayerVersion", 0)
