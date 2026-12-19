"""The WikiLean contributor CLI.

The wikilean-agent and classic wikilean commands share the site client,
configuration, login and validation code. Each submits work under the
volunteer's own WikiLean agent identity.

The package is standard library only. Nothing here holds a model credential,
and the WikiLean agent token never reaches the model call.
"""

VERSION = "0.3.0"

USER_AGENT = f"wikilean-cli/{VERSION} (+https://github.com/Deicyde/WikiLean)"
