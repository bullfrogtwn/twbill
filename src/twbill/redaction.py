"""One rule source for Python logs, native logs and report card masking."""

import pkgutil
import re

RULES = [
    line.split("\t")
    for line in pkgutil.get_data("twbill", "redaction_rules.tsv").decode("utf-8").splitlines()
    if line
]


def redact(text, secrets=(), *, only=None):
    for secret in sorted({s for s in secrets if len(s) >= 4}, key=len, reverse=True):
        text = text.replace(secret, "[已遮蔽]")
    for name, pattern, group, marker in RULES:
        if only is not None and name not in only:
            continue
        text = re.sub(
            pattern,
            lambda match, group=group, marker=marker: (
                (match.group(int(group)) if int(group) else "") + marker
            ),
            text,
        )
    return text
