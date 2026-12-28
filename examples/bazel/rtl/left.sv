`include "reset.svh"

module left (
    input  logic             clk,
    input  logic             rst,
    output types_pkg::word_t count
);
    always_ff @(posedge clk) begin
        if (`IN_RESET(rst)) count <= '0;
        else count <= count + 1;
    end
endmodule
