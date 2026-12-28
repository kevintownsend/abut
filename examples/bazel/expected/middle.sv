module middle (
    input logic clk,
    input  logic [7:0] ft_word_in,
    output logic [7:0] ft_word_out
);

    // abut: feedthrough for word
    assign ft_word_out = ft_word_in;
endmodule
