// Block A: drives an 8-bit value to D and a 1-bit flag to B.
module a (
    input  logic       clk,
    output logic [7:0] to_d,
    output logic       to_b
);
    always_ff @(posedge clk) begin
        to_d <= to_d + 8'd1;
        to_b <= ~to_b;
    end
endmodule
