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
    ({"top": "top", "route": [{"net": "n", "via": ["u_f"], "feedthrough": "a b"}]}, "identifier"),
    ({"top": "top", "route": [{"net": "n", "via": [{"feedthrough": "a"}]}]}, "an `instance`"),
    ({"top": "top", "route": [{"net": "n", "via": [{"instance": "u"}]}]}, "of u in `via`"),
    ({"top": "top", "route": [{"net": "n", "via": [{"instance": "u", "name": "a"}]}]},
     "unknown key.*name"),
    ({"top": "top", "route": [{"net": "n", "via": ["u", {"instance": "u", "feedthrough": "a"}]}]},
     "twice"),
    ({"top": "top", "route": [{"net": "n", "via": ["u"], "registers": -1}]}, "whole number"),
    ({"top": "top", "route": [{"net": "n", "via": ["u"], "registers": True}]}, "whole number"),
    ({"top": "top", "route": [{"net": "n", "via": [{"instance": "u", "registers": "1"}]}]},
     "`registers` of u in `via`"),
    ({"top": "top", "module": [{"name": "m", "clock": 1}]}, "`clock` must name a port"),
    ({"top": "top", "aligned": {"nets": ["a", "b"]}}, r"\[\[aligned\]\] tables"),
    ({"top": "top", "aligned": [{"nets": ["a"]}]}, "two or more"),
    ({"top": "top", "aligned": [{"nets": ["a", "a"]}]}, "two or more"),
    ({"top": "top", "aligned": [{"net": ["a", "b"]}]}, "unknown key.*net"),
    ({"top": "top", "module": {"name": "m"}}, r"\[\[module\]\] tables"),
    ({"top": "top", "module": [{"layout": "shared"}]}, "needs a `name`"),
    ({"top": "top", "module": [{"name": "m"}]}, "either `layout` or `groups`"),
    ({"top": "top", "module": [{"name": "m", "layout": "shared", "groups": []}]}, "either"),
    ({"top": "top", "module": [{"name": "m", "layout": "both"}]}, '"shared" or "unique"'),
    ({"top": "top", "module": [{"name": "m", "layout": "shared"}] * 2}, "more than one"),
    ({"top": "top", "module": [{"name": "m", "layout": "shared", "x": 1}]}, "unknown key.*x"),
    ({"top": "top", "module": [{"name": "m", "groups": []}]}, "must be a list"),
    ({"top": "top", "module": [{"name": "m", "groups": [{"name": "1a", "instances": ["u"]}]}]},
     "identifier"),
    ({"top": "top", "module": [{"name": "m", "groups": [{"name": "a"}]}]}, "must list its"),
])
def test_malformed(data, message):
    with pytest.raises(AbutError, match=message):
        parse_routes(data)
