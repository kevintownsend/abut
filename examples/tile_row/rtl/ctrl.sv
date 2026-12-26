// Sends each tile its own sequence of commands.
module ctrl (
    input  logic       clk,
    output logic [7:0] cmd0,
    output logic [7:0] cmd1,
    output logic [7:0] cmd2,
    output logic [7:0] cmd3
);
    always_ff @(posedge clk) begin
        cmd0 <= cmd0 + 8'd1;
        cmd1 <= cmd1 + 8'd3;
        cmd2 <= cmd2 + 8'd5;
        cmd3 <= cmd3 + 8'd7;
    end
endmodule
