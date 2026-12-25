"""Reading the routes file: malformed input is reported, not guessed at."""

import pytest

from abut.errors import AbutError
from abut.routes import parse_routes


def test_defaults_to_all_sinks():
    (route,) = parse_routes({"top": "top", "route": [{"net": "n", "via": ["u_f"]}]}).routes
    assert (route.net, route.via, route.to) == ("n", ["u_f"], None)


@pytest.mark.parametrize(("data", "message"), [
    ({}, "top module"),
    ({"top": "top", "placement": {}}, "unknown key.*placement"),
    ({"top": "top", "route": {"net": "n"}}, r"\[\[route\]\] tables"),
    ({"top": "top", "route": [{"via": ["u_f"]}]}, "needs a `net`"),
    ({"top": "top", "route": [{"net": "n"}]}, "`via` must list"),
    ({"top": "top", "route": [{"net": "n", "via": []}]}, "`via` must list"),
    ({"top": "top", "route": [{"net": "n", "via": "u_f"}]}, "`via` must list"),
    ({"top": "top", "route": [{"net": "n", "via": ["u_f", "u_f"]}]}, "twice"),
    ({"top": "top", "route": [{"net": "n", "via": ["u_f"], "to": []}]}, "`to` must list"),
    ({"top": "top", "route": [{"net": "n", "via": ["u_f"], "too": ["u_t"]}]}, "unknown key.*too"),
])
def test_malformed(data, message):
    with pytest.raises(AbutError, match=message):
        parse_routes(data)
