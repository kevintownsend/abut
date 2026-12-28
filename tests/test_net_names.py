"""Nets that have two names in the top module, because they leave a wrapper by two ports."""

import pytest

from abut.cli import main

BLOCKS = """
module src (output logic [3:0] o); assign o = 4'd1; endmodule
module snk #(parameter W = 4) (input logic [W-1:0] i); endmodule
module mid (); endmodule
"""

# As in OpenTitan's Darjeeling: the driver's net goes to both ports by an `assign`.
TWO_PORTS = """
module cl (output logic [3:0] x_o, output logic [3:0] y_o);
    logic [3:0] n;
    assign x_o = n;
    assign y_o = n;
    src u_s (.o(n));
    mid u_f ();
    snk u_r (.i(n));
endmodule
module top (output logic [3:0] a);
    logic [3:0] b;
    cl  u_cl (.x_o(b), .y_o(a));
    snk u_t (.i(b));
endmodule
"""


@pytest.fixture
def nets(tmp_path, capsys):
    """Run `abut nets`, and return its rows and its notes."""
    def run(text: str, *args: str, routes: str = "") -> tuple[list[list[str]], list[str]]:
        source = tmp_path / "design.sv"
        source.write_text(BLOCKS + text)
        options = ["--top", "top"]
        if routes:
            (tmp_path / "routes.toml").write_text(f'top = "top"\n{routes}')
            options = ["-r", str(tmp_path / "routes.toml")]
        assert main(["nets", *options, "--open", "cl", *args, str(source)]) == 0
        lines = capsys.readouterr().out.splitlines()
        end = next(i for i, line in enumerate(lines) if "net(s) between" in line)
        return [line.split() for line in lines[1:end]], [
            line for line in lines[end:] if line.startswith("note: ")]
    return run


NOTE = ("note: b from u_cl.u_s is also called a; blocks reached by both names are listed under b, "
        "and a route to them can use either name")


def test_listed_once_under_the_name_with_more_readers(nets):
    rows, notes = nets(TWO_PORTS)
    assert rows == [["b", "4", "u_cl.u_s", "u_t"], ["b", "4", "u_cl.u_s", "u_cl.u_r"]]
    assert notes == [NOTE]


def test_ports_do_not_change_the_choice(nets):
    rows, notes = nets(TWO_PORTS, "--ports")
    assert sorted(rows) == [["a", "4", "u_cl.u_s", "(port)"],
                            ["b", "4", "u_cl.u_s", "u_cl.u_r"], ["b", "4", "u_cl.u_s", "u_t"]]
    assert notes == [NOTE]


@pytest.mark.parametrize("name", ["a", "b"])
def test_route_by_either_name_is_shown(nets, name):
    rows, _ = nets(TWO_PORTS, routes=f"""
        [[route]]
        net = "{name}"
        via = ["u_cl.u_f"]
        to = ["u_cl.u_r"]
    """)
    assert rows == [["b", "4", "u_cl.u_s", "u_t", "-"],
                    ["b", "4", "u_cl.u_s", "u_cl.u_r", "u_cl.u_f"]]


PART = """
module cl (output logic [3:0] x_o, output logic [1:0] y_o);
    src u_s (.o(x_o));
    assign y_o = x_o[2:1];
    snk          u_r (.i(x_o));
    snk #(.W(2)) u_h (.i(x_o[2:1]));
    snk #(.W(1)) u_1 (.i(x_o[1]));
endmodule
module top (output logic q);
    logic [3:0] b;
    logic [1:0] a;
    cl           u_cl (.x_o(b), .y_o(a));
    snk #(.W(2)) u_t1 (.i(a));
    snk #(.W(2)) u_t2 (.i(a));
endmodule
"""


def test_second_name_for_a_part(nets):
    """The name that has more of the driver's bits is the one for all blocks inside."""
    rows, notes = nets(PART)
    assert [(row[0], row[3]) for row in rows] == [
        ("a", "u_t1"), ("a", "u_t2"), ("b", "u_cl.u_r"), ("b[2:1]", "u_cl.u_h"),
        ("b[1]", "u_cl.u_1")]
    assert notes == [
        "note: parts of b from u_cl.u_s are also in a; blocks reached by both names are listed "
        "under b, and a route to them can use either name"]


@pytest.mark.parametrize(("name", "sink"), [
    ("b", "u_r"), ("a", "u_r"), ("b[2:1]", "u_h"), ("a", "u_h"), ("b[1]", "u_1"), ("a[0]", "u_1")])
def test_route_by_a_name_that_nothing_outside_reads(nets, name, sink):
    """Only `u_t1` and `u_t2` are outside, and they read `a`."""
    rows, _ = nets(PART.replace("src u_s", "mid u_f ();\n    src u_s"), routes=f"""
        [[route]]
        net = "{name}"
        via = ["u_cl.u_f"]
        to = ["u_cl.{sink}"]
    """)
    # `a` is only a part of what `u_r` reads.
    via = "-" if (name, sink) == ("a", "u_r") else "u_cl.u_f"
    assert {row[3]: row[4] for row in rows}[f"u_cl.{sink}"] == via


def test_two_parts_of_one_net(nets):
    rows, notes = nets("""
        module cl (output logic [3:0] x_o, output logic [3:0] y_o);
            src u_s (.o(x_o));
            assign y_o = x_o;
            snk u_r (.i(x_o));
        endmodule
        module top ();
            logic [7:0] bus;
            cl  u_cl (.x_o(bus[3:0]), .y_o(bus[7:4]));
            snk #(.W(8)) u_t (.i(bus));
        endmodule
    """)
    assert [row[0] for row in rows if row[3] == "u_cl.u_r"] == ["bus[3:0]"]
    assert [row[0] for row in rows if row[3] == "u_t"] == ["bus[3:0]", "bus[7:4]"]
    assert len(notes) == 1 and "bus[3:0] from u_cl.u_s is also called bus[7:4]" in notes[0]


def test_logic_that_reads_the_net_is_noted_once(nets):
    text = TWO_PORTS.replace("snk u_r (.i(n));", "snk u_r (.i(n)); logic z; assign z = ^n;")
    _, notes = nets(text)
    assert len(notes) == 2 and notes[1] == NOTE
    assert notes[0].startswith("note: b is also read at design.sv:")


def test_one_port_read_twice_is_not_an_alias(nets):
    """Two sinks, or two bits of a port, on the same net are different connections."""
    rows, notes = nets("""
        module cl (output logic [3:0] x_o);
            src u_s (.o(x_o));
            snk u_r (.i({x_o[1:0], x_o[1:0]}));
            snk u_q (.i(x_o));
        endmodule
        module top ();
            logic [3:0] b;
            cl u_cl (.x_o(b));
        endmodule
    """)
    assert [(row[0], row[3]) for row in rows] == [("b[1:0]", "u_cl.u_r"), ("b", "u_cl.u_q")]
    assert notes == []
