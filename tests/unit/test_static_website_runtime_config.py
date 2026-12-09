"""
StaticWebSiteStack: a runtime config file (assets.runtime_config) written next to the
site's files at deploy time, with values read from SSM by CloudFormation.

Geek Cafe, LLC
MIT License. See Project Root for the license information.
"""
import json
from pathlib import Path

import aws_cdk as cdk
import pytest
from aws_cdk import App
from aws_cdk.assertions import Template

from cdk_factory.configurations.deployment import DeploymentConfig
from cdk_factory.configurations.stack import StackConfig
from cdk_factory.stack_library.websites.static_website_stack import StaticWebSiteStack
from cdk_factory.workload.workload_factory import WorkloadConfig

API_URL_PATH = "/my-app/dev/api/api_url"


@pytest.fixture
def site(tmp_path):
    """A built single-page app, including a placeholder config.json from the build."""
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>app</title>")
    (dist / "config.json").write_text('{"apiBaseUrl": ""}')
    (dist / "assets").mkdir()
    (dist / "assets" / "app.js").write_text("console.log(1)")
    return tmp_path


def build(site_dir: Path, assets: dict):
    app = App(outdir=str(site_dir / "cdk.out"))
    workload = WorkloadConfig(
        {"workload": {"name": "test", "devops": {"name": "test"}, "paths": [str(site_dir)]}}
    )
    workload.paths = [str(site_dir)]
    deployment = DeploymentConfig(
        workload=workload.dictionary, deployment={"name": "dev", "environment": "dev"}
    )
    stack_config = StackConfig(
        {
            "name": "admin",
            "module": "static_website_stack",
            "bucket": {"create": True, "name": "test-admin-bucket"},
            "cloudfront": {"restrict_to_known_hosts": False},
            "assets": assets,
        },
        workload=workload.dictionary,
    )
    stack = StaticWebSiteStack(
        app, "AdminStack", env=cdk.Environment(account="123456789012", region="us-east-1")
    )
    stack.build(stack_config=stack_config, deployment=deployment, workload=workload)
    assembly = app.synth()
    return Template.from_stack(stack), assembly


def _deployment(template):
    (resource,) = template.find_resources("Custom::CDKBucketDeployment").values()
    return resource["Properties"]


def _ssm_parameter_defaults(template):
    return {
        p.get("Default")
        for p in template.to_json().get("Parameters", {}).values()
        if "SSM::Parameter" in p.get("Type", "")
        and not str(p.get("Default", "")).startswith("/cdk-bootstrap/")
    }


BASE = {"path": "dist", "enable_versioning": False}


def test_without_runtime_config_only_the_build_is_deployed(site):
    template, _ = build(site, dict(BASE))
    assert len(_deployment(template)["SourceObjectKeys"]) == 1
    assert _ssm_parameter_defaults(template) == set()


def test_the_runtime_config_is_a_second_source_with_deploy_time_values(site):
    template, _ = build(
        site,
        {
            **BASE,
            "runtime_config": {
                "file": "config.json",
                "values": {"mode": "remote"},
                "ssm_values": {"apiBaseUrl": API_URL_PATH},
            },
        },
    )
    props = _deployment(template)
    assert len(props["SourceObjectKeys"]) == 2
    # The SSM value is a CloudFormation parameter, resolved at deploy time.
    assert API_URL_PATH in _ssm_parameter_defaults(template)
    markers = json.dumps(props.get("SourceMarkers", []))
    assert "Ref" in markers  # the marker that the deployment fills in with the value


def test_the_build_output_copy_of_the_file_is_left_out(site):
    _, assembly = build(
        site, {**BASE, "runtime_config": {"file": "config.json", "values": {"a": 1}}}
    )
    out = Path(assembly.directory)
    asset_dirs = [d for d in out.iterdir() if d.is_dir() and d.name.startswith("asset.")]
    site_assets = [d for d in asset_dirs if (d / "index.html").exists()]
    assert site_assets, "the site's files were not packaged"
    for d in site_assets:
        assert not (d / "config.json").exists()
        assert (d / "assets" / "app.js").exists()


def test_static_values_only(site):
    template, _ = build(site, {**BASE, "runtime_config": {"values": {"mode": "remote"}}})
    assert len(_deployment(template)["SourceObjectKeys"]) == 2
    assert _ssm_parameter_defaults(template) == set()


@pytest.mark.parametrize(
    "runtime_config, message",
    [
        ("config.json", "must be an object"),
        ({"file": "../escape.json", "values": {}}, "file name inside the site"),
        ({"values": []}, "must be objects"),
        ({"ssm_values": {"x": "no-leading-slash"}}, "starting with /"),
        ({"values": {"x": 1}, "ssm_values": {"x": "/a"}}, "both values and ssm_values: x"),
    ],
)
def test_bad_runtime_config_is_refused(site, runtime_config, message):
    with pytest.raises(ValueError, match=message):
        build(site, {**BASE, "runtime_config": runtime_config})
