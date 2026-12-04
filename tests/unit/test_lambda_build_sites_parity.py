"""
Guard: zip and Docker Lambdas must honor the same ``lambda_config`` settings.

A Lambda is built in two places: ``lambda_function_utilities.py`` (zip,
``aws_lambda.Function``) and ``lambda_function_docker_construct.py`` (Docker,
``aws_lambda.DockerImageFunction``). A config key passed in only one of them is
silently ignored for the other kind of Lambda (``reserved_concurrent_executions``
was missing from the Docker path). This test compares the ``lambda_config.<x>``
keyword arguments of both calls.
"""

import ast
from pathlib import Path

import cdk_factory

SOURCE_ROOT = Path(cdk_factory.__file__).parent
ZIP_BUILDER = SOURCE_ROOT / "utilities" / "lambda_function_utilities.py"
DOCKER_BUILDER = SOURCE_ROOT / "constructs" / "lambdas" / "lambda_function_docker_construct.py"

# Settings that only make sense for zip Lambdas (Docker images carry their own).
ZIP_ONLY = {"handler", "runtime"}


def _config_keywords(path: Path, call_name: str) -> set:
    """``lambda_config.<attr>`` values passed as keywords to ``aws_lambda.<call_name>(...)``."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == call_name
        ):
            return {
                keyword.value.attr
                for keyword in node.keywords
                if isinstance(keyword.value, ast.Attribute)
                and isinstance(keyword.value.value, ast.Name)
                and keyword.value.value.id == "lambda_config"
            }
    raise AssertionError(f"aws_lambda.{call_name}(...) not found in {path}")


def test_docker_lambdas_receive_every_shared_setting():
    zip_settings = _config_keywords(ZIP_BUILDER, "Function") - ZIP_ONLY
    docker_settings = _config_keywords(DOCKER_BUILDER, "DockerImageFunction")
    assert zip_settings - docker_settings == set()


def test_reserved_concurrency_reaches_both_builders():
    assert "reserved_concurrent_executions" in _config_keywords(ZIP_BUILDER, "Function")
    assert "reserved_concurrent_executions" in _config_keywords(DOCKER_BUILDER, "DockerImageFunction")
