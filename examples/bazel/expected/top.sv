module top (
    input  logic clk,
    input  logic rst,
    output logic odd
);
    types_pkg::word_t word;

    // abut: nets driven by feedthroughs
    types_pkg::word_t word__ft_u_middle;

    left u_left (.clk(clk), .rst(rst), .count(word));
    middle u_middle (.clk(clk), .ft_word_in(word), .ft_word_out(word__ft_u_middle));
    right u_right (.clk(clk), .count(word__ft_u_middle), .odd(odd));
endmodule
