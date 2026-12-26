// Registers the result of each tile.
module collect (
    input  logic       clk,
    input  logic [7:0] res0,
    input  logic [7:0] res1,
    input  logic [7:0] res2,
    input  logic [7:0] res3,
    output logic [7:0] out0,
    output logic [7:0] out1,
    output logic [7:0] out2,
    output logic [7:0] out3
);
    always_ff @(posedge clk) begin
        out0 <= res0;
        out1 <= res1;
        out2 <= res2;
        out3 <= res3;
    end
endmodule
