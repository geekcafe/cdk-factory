"""Custom security headers and custom header arrays on the CloudFront response headers policy."""
import pytest
from aws_cdk.assertions import Match

from tests.unit.test_cloudfront_grant_read import _build_template_response_headers

POLICY = "AWS::CloudFront::ResponseHeadersPolicy"


def _config(template):
    policies = template.find_resources(POLICY)
    assert len(policies) == 1
    return next(iter(policies.values()))["Properties"]["ResponseHeadersPolicyConfig"]


def test_security_headers_block_builds_expected_headers():
    template = _build_template_response_headers(
        {
            "name": "app-security",
            "security_headers": {
                "strict_transport_security": {
                    "max_age_seconds": 31536000,
                    "include_subdomains": True,
                },
                "frame_options": {"value": "DENY"},
                "content_type_options": {},
                "referrer_policy": {"value": "strict-origin-when-cross-origin"},
                "content_security_policy": {"value": "frame-ancestors 'none'"},
            },
        }
    )
    sec = _config(template)["SecurityHeadersConfig"]
    assert sec["StrictTransportSecurity"] == {
        "AccessControlMaxAgeSec": 31536000,
        "IncludeSubdomains": True,
        "Override": True,
        "Preload": False,
    }
    assert sec["FrameOptions"] == {"FrameOption": "DENY", "Override": True}
    assert sec["ContentTypeOptions"] == {"Override": True}
    assert sec["ReferrerPolicy"]["ReferrerPolicy"] == "strict-origin-when-cross-origin"
    assert sec["ContentSecurityPolicy"]["ContentSecurityPolicy"] == "frame-ancestors 'none'"


def test_disabled_header_is_omitted():
    template = _build_template_response_headers(
        {
            "name": "app-security",
            "security_headers": {
                "content_type_options": {},
                "frame_options": {"enabled": False, "value": "DENY"},
            },
        }
    )
    sec = _config(template)["SecurityHeadersConfig"]
    assert "ContentTypeOptions" in sec
    assert "FrameOptions" not in sec


def test_report_only_csp_becomes_custom_header():
    template = _build_template_response_headers(
        {
            "name": "app-security",
            "security_headers": {
                "content_security_policy": {
                    "value": "default-src 'self'",
                    "report_only": True,
                }
            },
        }
    )
    config = _config(template)
    assert "SecurityHeadersConfig" not in config
    assert config["CustomHeadersConfig"]["Items"] == [
        {
            "Header": "Content-Security-Policy-Report-Only",
            "Value": "default-src 'self'",
            "Override": True,
        }
    ]


def test_custom_headers_array_skips_disabled_entries():
    template = _build_template_response_headers(
        {
            "name": "extra",
            "custom_headers": [
                {"header": "Permissions-Policy", "value": "camera=()"},
                {"header": "X-Off", "value": "x", "enabled": False},
            ],
        }
    )
    items = _config(template)["CustomHeadersConfig"]["Items"]
    assert [i["Header"] for i in items] == ["Permissions-Policy"]


def test_cors_still_works_alongside_security_headers():
    template = _build_template_response_headers(
        {
            "name": "both",
            "cors": {"access_control_allow_origins": ["https://example.com"]},
            "security_headers": {"content_type_options": {}},
        }
    )
    config = _config(template)
    assert "CorsConfig" in config and "SecurityHeadersConfig" in config


@pytest.mark.parametrize(
    "block, message",
    [
        ({"frame_options": {"value": "ALLOW"}}, "frame_options.value"),
        ({"referrer_policy": {"value": "bogus"}}, "referrer_policy.value"),
        ({"bogus_header": {}}, "Unknown security_headers"),
        ({"content_security_policy": {}}, "content_security_policy.value"),
    ],
)
def test_invalid_security_headers_are_rejected(block, message):
    with pytest.raises(ValueError, match=message):
        _build_template_response_headers({"name": "bad", "security_headers": block})


def test_custom_header_requires_header_and_value():
    with pytest.raises(ValueError, match="custom_headers"):
        _build_template_response_headers({"name": "bad", "custom_headers": [{"header": "X"}]})
