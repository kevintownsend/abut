module top (
    input  logic clk,
    input  logic rst,
    output logic odd
);
    types_pkg::word_t word;

    left u_left (.clk(clk), .rst(rst), .count(word));
    middle u_middle (.clk(clk));
    right u_right (.clk(clk), .count(word), .odd(odd));
endmodule
