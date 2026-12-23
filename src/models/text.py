from typing import Annotated

from pydantic import StringConstraints

# PostgreSQL text cannot contain NUL, so it must be refused before it reaches a query.
StorableText = Annotated[str, StringConstraints(pattern=r"^[^\x00]*$")]
