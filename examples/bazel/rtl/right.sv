module right (
    input  logic             clk,
    input  types_pkg::word_t count,
    output logic             odd
);
    always_ff @(posedge clk) odd <= ^count;
endmodule
