"""Lambda execution role tags (NE-421: aplos:ses-sender principal tag)."""
import pytest

from cdk_factory.configurations.resources.lambda_function import LambdaFunctionConfig


def _config(extra):
    return LambdaFunctionConfig({"name": "fn", "src": "./src", "handler": "app.handler", **extra})


def test_role_tags_default_empty():
    assert _config({}).role_tags == {}


def test_role_tags_are_strings():
    assert _config({"role_tags": {"aplos:ses-sender": True}}).role_tags == {"aplos:ses-sender": "True"}
    assert _config({"role_tags": {"aplos:ses-sender": "true"}}).role_tags == {"aplos:ses-sender": "true"}


def test_role_tags_must_be_an_object():
    with pytest.raises(ValueError):
        _config({"role_tags": ["aplos:ses-sender"]}).role_tags
