// Intended placement, for the reader only; abut does not use it:
//
//   +-----+-----+
//   | u_a | u_b |
//   +-----+-----+
//   | u_c | u_d |
//   +-----+-----+
//
// u_a and u_d touch only at a corner, so a_to_d needs a feedthrough
// (see ../routes.toml).
module top (
    input  logic       clk,
    output logic       flag_q,
    output logic [7:0] data_q,
    output logic [3:0] count
);
    logic [7:0] a_to_d;
    logic       a_to_b;

    a u_a (.clk(clk), .to_d(a_to_d), .to_b(a_to_b));
    b u_b (.clk(clk), .from_a(a_to_b), .flag_q(flag_q));
    c u_c (.clk(clk), .count(count));
    d u_d (.clk(clk), .from_a(a_to_d), .data_q(data_q));
endmodule
