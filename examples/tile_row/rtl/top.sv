// Intended placement, for the reader only; abut does not use it:
//
//   +--------+ +------+ +------+ +------+ +------+ +-----------+
//   | u_ctrl | | u_t0 | | u_t1 | | u_t2 | | u_t3 | | u_collect |
//   +--------+ +------+ +------+ +------+ +------+ +-----------+
//
// Commands go from u_ctrl to every tile, and results from every tile to
// u_collect, so most of them have to cross other tiles (see ../routes.toml).
// The gaps are narrow: enough for short wires between facing pins.
module top (
    input  logic       clk,
    output logic [7:0] out0,
    output logic [7:0] out1,
    output logic [7:0] out2,
    output logic [7:0] out3
);
    logic [7:0] cmd0, cmd1, cmd2, cmd3;
    logic [7:0] res0, res1, res2, res3;

    ctrl u_ctrl (.clk(clk), .cmd0(cmd0), .cmd1(cmd1), .cmd2(cmd2), .cmd3(cmd3));

    tile u_t0 (.clk(clk), .cmd(cmd0), .res(res0));
    tile u_t1 (.clk(clk), .cmd(cmd1), .res(res1));
    tile u_t2 (.clk(clk), .cmd(cmd2), .res(res2));
    tile u_t3 (.clk(clk), .cmd(cmd3), .res(res3));

    collect u_collect (
        .clk(clk),
        .res0(res0), .res1(res1), .res2(res2), .res3(res3),
        .out0(out0), .out1(out1), .out2(out2), .out3(out3)
    );
endmodule
