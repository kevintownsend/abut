// Block B: consumes a flag from A.
module b (
    input  logic clk,
    input  logic from_a,
    output logic flag_q
);
    always_ff @(posedge clk) flag_q <= from_a;
endmodule
