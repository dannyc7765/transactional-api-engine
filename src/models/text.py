from typing import Annotated

from pydantic import AfterValidator, StringConstraints
from pydantic_core import PydanticKnownError


def _require_utf8(value: str) -> str:
    try:
        value.encode()
    except UnicodeEncodeError:
        raise PydanticKnownError("string_unicode") from None
    return value


# JSON can carry half of a surrogate pair ("\ud800"), which cannot be encoded for hashing or storage.
Utf8Text = Annotated[str, AfterValidator(_require_utf8)]

# PostgreSQL text cannot contain NUL either, so it must be refused before it reaches a query.
# The pattern check also refuses text that is not valid Unicode.
StorableText = Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]
