// One tile of the row: adds up its commands.
module tile (
    input  logic       clk,
    input  logic [7:0] cmd,
    output logic [7:0] res
);
    always_ff @(posedge clk) res <= res + cmd;
endmodule : tile
