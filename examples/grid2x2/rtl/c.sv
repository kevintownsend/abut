// Block C: a free-running counter, not connected to the other blocks.
module c (
    input  logic       clk,
    output logic [3:0] count
);
    always_ff @(posedge clk) count <= count + 4'd1;
endmodule
