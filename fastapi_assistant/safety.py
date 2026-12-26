"""Offline allowlists shared by the capture SDK and the workbench."""
import math
import re

_PRIVATE = re.compile(
    r"password|passwd|secret|token|cookie|authorization|apikey|session|authcode|"
    r"authkey|accesskey|privatekey|signature|fullname|email|phone|mobile|idcard|"
    r"creditcard|address|credential|bearer|csrf|xsrf|passphrase|pincode|securitycode|"
    r"username|realname|密码|邮箱|手机|身份证|姓名|^(auth|xauth|key|pwd|pass|jwt|tel|sid)$", re.I)
_SHORT = re.compile(r"(?:^|[^a-z0-9])(?:pin|otp|cvv|ssn)(?:$|[^a-z0-9])", re.I)
TYPES = {"integer", "string", "boolean", "array", "number", "object", "null"}
LENGTHS = {"minLength", "maxLength", "minItems", "maxItems"}
BOUNDS = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"}


def is_private_key(key):
    words = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(key))
    compact = re.sub(r"[-_.\s]", "", words)
    return bool(_PRIVATE.search(compact) or _SHORT.search(words) or _SHORT.search(compact))


def non_null(schema):
    """Only unwrap an unambiguous nullable branch for navigation and display."""
    if not isinstance(schema, dict):
        return {}
    for _ in range(8):
        branches = schema.get("anyOf")
        if not isinstance(branches, list) or not all(isinstance(b, dict) for b in branches):
            break
        concrete = [b for b in branches if b.get("type") != "null"]
        if len(concrete) != 1 or len(concrete) == len(branches):
            break
        schema = {**concrete[0], **{k: v for k, v in schema.items() if k != "anyOf"}}
    return schema


def safe_limits(schema):
    result = {}
    for key, value in non_null(schema).items():
        if key == "type" and isinstance(value, str) and value in TYPES:
            result[key] = value
        elif key in LENGTHS and type(value) is int and 0 <= value <= 10**15:
            result[key] = value
        elif (key in BOUNDS and type(value) in (int, float)
              and abs(value) <= 10**15 and math.isfinite(value)):
            result[key] = value
    return result
