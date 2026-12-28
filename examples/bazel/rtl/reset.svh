`ifdef ACTIVE_LOW_RESET
`define IN_RESET(rst) (!(rst))
`else
`define IN_RESET(rst) (rst)
`endif
