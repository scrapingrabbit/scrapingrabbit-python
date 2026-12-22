"""Support for API parameters whose name is a Python keyword, such as `from`. Used by the generated methods."""
from keyword import iskeyword
from typing import Dict, Optional


def with_keyword_params(query: Dict[str, Optional[str]], by_api_name: Dict[str, str]) -> Dict[str, Optional[str]]:
    """The query with parameters passed as `**{"from": ...}` filled in. They can also be passed as `from_=...`."""
    for name, value in by_api_name.items():
        if name not in query or not iskeyword(name):
            raise TypeError(f"unexpected keyword argument {name!r}")
        if query[name] is not None:
            raise TypeError(f"{name!r} was passed twice, as {name}_ and as {name}")
        query[name] = value
    return query
