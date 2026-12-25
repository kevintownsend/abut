// Block D: consumes an 8-bit value from A.
module d (
    input  logic       clk,
    input  logic [7:0] from_a,
    output logic [7:0] data_q
);
    always_ff @(posedge clk) data_q <= from_a;
endmodule
