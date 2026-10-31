"""
Regression: an alias record with an unsupported ``target_type`` appended to an
undefined ``missing_configurations`` name and raised ``NameError``. It must
instead be collected on ``self._missing_configurations`` and surface as the
stack's standard explicit ``ValueError`` listing every missing configuration.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from aws_cdk import App

from cdk_factory.stack_library.route53.route53_stack import Route53Stack


def test_unsupported_alias_target_type_raises_explicit_value_error():
    stack = Route53Stack(App(), "UnsupportedAliasStack")
    stack.hosted_zone = MagicMock()
    stack.route53_config = SimpleNamespace(
        records=[
            {
                "name": "app.example.com",
                "type": "A",
                "alias": {"target_type": "not-a-real-target", "target_value": "x"},
            }
        ]
    )

    with pytest.raises(ValueError, match="Unsupported alias target type: not-a-real-target"):
        stack._create_dns_records_new()

    assert stack._missing_configurations == [
        "Unsupported alias target type: not-a-real-target"
    ]
