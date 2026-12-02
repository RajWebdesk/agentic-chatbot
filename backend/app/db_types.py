"""A SQLAlchemy column type for pgvector's `vector(N)` (Phase 5).

It is written here, in a few lines, so the project needs no extra package for it. The database
extension itself is enabled by migration 0001.

A vector goes to PostgreSQL as text such as "[0.1,0.2]" and is cast to `vector(N)` there, and
comes back as a list of floats. Only finite numbers of exactly the right length are accepted,
so a wrong-sized or damaged embedding fails loudly before it can be saved.
"""

import math

from sqlalchemy import cast
from sqlalchemy.types import UserDefinedType


class Vector(UserDefinedType):
    cache_ok = True

    def __init__(self, dimensions: int) -> None:
        if dimensions < 1:
            raise ValueError("dimensions must be at least 1")
        self.dimensions = dimensions

    def get_col_spec(self, **kw) -> str:
        return f"vector({self.dimensions})"

    def bind_processor(self, dialect):
        def process(value):
            if value is None:
                return None
            return vector_literal(value, self.dimensions)

        return process

    def bind_expression(self, bindvalue):
        return cast(bindvalue, self)

    def result_processor(self, dialect, coltype):
        def process(value):
            if value is None:
                return None
            return [float(part) for part in value.strip("[]").split(",") if part]

        return process


def vector_literal(values, dimensions: int) -> str:
    """'[0.1,0.2]' for a list of numbers; ValueError if the size is wrong or a number is not finite."""
    numbers = [float(v) for v in values]
    if len(numbers) != dimensions:
        raise ValueError(f"expected {dimensions} numbers in the embedding, got {len(numbers)}")
    if not all(math.isfinite(n) for n in numbers):
        raise ValueError("the embedding contains a value that is not a finite number")
    return "[" + ",".join(repr(n) for n in numbers) + "]"
