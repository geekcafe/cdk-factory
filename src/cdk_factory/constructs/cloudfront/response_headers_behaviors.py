"""
Builders for CloudFront response headers behaviors (CORS, security headers,
custom headers). Shared by the generic distribution construct and the
multi-tenant site hosting stack.
Geek Cafe, LLC
Maintainers: Eric Wilson
MIT License.  See Project Root for the license information.
"""
from typing import Any, Dict, List, Optional

from aws_cdk import Duration
from aws_cdk import aws_cloudfront as cloudfront


def build_cors_behavior(
    cors_config: Dict[str, Any],
) -> cloudfront.ResponseHeadersCorsBehavior:
    allow_origins = cors_config.get("access_control_allow_origins", ["*"])
    allow_headers = cors_config.get("access_control_allow_headers", ["*"])
    allow_methods = cors_config.get(
        "access_control_allow_methods", ["GET", "HEAD", "OPTIONS"]
    )
    expose_headers = cors_config.get("access_control_expose_headers")
    allow_credentials = cors_config.get("access_control_allow_credentials", False)
    max_age_seconds = cors_config.get("access_control_max_age_seconds", 600)
    origin_override = cors_config.get("origin_override", True)

    return cloudfront.ResponseHeadersCorsBehavior(
        access_control_allow_origins=allow_origins,
        access_control_allow_headers=allow_headers,
        access_control_allow_methods=allow_methods,
        access_control_allow_credentials=allow_credentials,
        access_control_expose_headers=expose_headers if expose_headers else [],
        access_control_max_age=Duration.seconds(max_age_seconds),
        origin_override=origin_override,
    )

def build_security_headers_behavior(
    security_config: Optional[Dict[str, Any]],
) -> Optional[cloudfront.ResponseSecurityHeadersBehavior]:
    """
    Build the security headers behavior from a "security_headers" block.

    Every header is opt-in and can be switched off with "enabled": false, so a
    config can keep a header's settings and toggle it without deleting them:

        "security_headers": {
            "strict_transport_security": {
                "enabled": true, "max_age_seconds": 31536000,
                "include_subdomains": true, "preload": false, "override": true
            },
            "frame_options": {"enabled": true, "value": "DENY"},
            "content_type_options": {"enabled": true},
            "referrer_policy": {
                "enabled": true, "value": "strict-origin-when-cross-origin"
            },
            "content_security_policy": {
                "enabled": true, "value": "frame-ancestors 'none'"
            }
        }

    A "content_security_policy" with "report_only": true is not part of this
    behavior (CloudFront has no report-only field there); it is emitted as a
    Content-Security-Policy-Report-Only custom header instead.
    """
    if not security_config:
        return None

    def active(key: str) -> Optional[Dict[str, Any]]:
        block = security_config.get(key)
        if block is None or not block.get("enabled", True):
            return None
        return block

    unknown = set(security_config) - {
        "strict_transport_security",
        "frame_options",
        "content_type_options",
        "referrer_policy",
        "content_security_policy",
    }
    if unknown:
        raise ValueError(
            f"Unknown security_headers keys: {', '.join(sorted(unknown))}"
        )

    kwargs: Dict[str, Any] = {}

    hsts = active("strict_transport_security")
    if hsts is not None:
        kwargs["strict_transport_security"] = cloudfront.ResponseHeadersStrictTransportSecurity(
            access_control_max_age=Duration.seconds(
                int(hsts.get("max_age_seconds", 31536000))
            ),
            include_subdomains=bool(hsts.get("include_subdomains", False)),
            preload=bool(hsts.get("preload", False)),
            override=bool(hsts.get("override", True)),
        )

    frame = active("frame_options")
    if frame is not None:
        value = str(frame.get("value", "DENY")).upper()
        options = {
            "DENY": cloudfront.HeadersFrameOption.DENY,
            "SAMEORIGIN": cloudfront.HeadersFrameOption.SAMEORIGIN,
        }
        if value not in options:
            raise ValueError(
                f"frame_options.value must be DENY or SAMEORIGIN, got '{value}'"
            )
        kwargs["frame_options"] = cloudfront.ResponseHeadersFrameOptions(
            frame_option=options[value],
            override=bool(frame.get("override", True)),
        )

    sniff = active("content_type_options")
    if sniff is not None:
        kwargs["content_type_options"] = cloudfront.ResponseHeadersContentTypeOptions(
            override=bool(sniff.get("override", True))
        )

    referrer = active("referrer_policy")
    if referrer is not None:
        value = str(referrer.get("value", "strict-origin-when-cross-origin"))
        policies = {
            p.name.lower().replace("_", "-"): p
            for p in cloudfront.HeadersReferrerPolicy
        }
        if value not in policies:
            raise ValueError(
                f"referrer_policy.value '{value}' is not valid. "
                f"Supported: {', '.join(sorted(policies))}"
            )
        kwargs["referrer_policy"] = cloudfront.ResponseHeadersReferrerPolicy(
            referrer_policy=policies[value],
            override=bool(referrer.get("override", True)),
        )

    csp = active("content_security_policy")
    if csp is not None and not csp.get("report_only", False):
        if not csp.get("value"):
            raise ValueError("content_security_policy.value is required")
        kwargs["content_security_policy"] = cloudfront.ResponseHeadersContentSecurityPolicy(
            content_security_policy=csp["value"],
            override=bool(csp.get("override", True)),
        )

    return cloudfront.ResponseSecurityHeadersBehavior(**kwargs) if kwargs else None

def build_custom_headers_behavior(
    security_config: Optional[Dict[str, Any]],
    custom_headers_config: Optional[List[Dict[str, Any]]],
) -> Optional[cloudfront.ResponseCustomHeadersBehavior]:
    """
    Build custom response headers from a "custom_headers" array, so a new
    header is a config entry rather than a code change:

        "custom_headers": [
            {"header": "Permissions-Policy", "value": "camera=()", "override": true},
            {"header": "X-Example", "value": "x", "enabled": false}
        ]

    A report-only CSP from "security_headers.content_security_policy" is added
    here as Content-Security-Policy-Report-Only.
    """
    entries: List[Dict[str, Any]] = []
    for item in custom_headers_config or []:
        if not item.get("enabled", True):
            continue
        if not item.get("header") or item.get("value") is None:
            raise ValueError(
                "Each custom_headers entry needs 'header' and 'value'"
            )
        entries.append(item)

    csp = (security_config or {}).get("content_security_policy")
    if csp and csp.get("enabled", True) and csp.get("report_only", False):
        if not csp.get("value"):
            raise ValueError("content_security_policy.value is required")
        entries.append(
            {
                "header": "Content-Security-Policy-Report-Only",
                "value": csp["value"],
                "override": csp.get("override", True),
            }
        )

    if not entries:
        return None
    return cloudfront.ResponseCustomHeadersBehavior(
        custom_headers=[
            cloudfront.ResponseCustomHeader(
                header=item["header"],
                value=str(item["value"]),
                override=bool(item.get("override", True)),
            )
            for item in entries
        ]
    )
