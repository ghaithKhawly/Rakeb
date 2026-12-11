export const WALK_DISTANCE_REF_M = 400;
export const WALK_LINEAR_COEFF = 1.0;
export const WALK_EXP_COEFF = 0.1;
export const WALK_EXP_SCALE_M = 800;

export const TRANSFER_REF = 1.0;
export const TRANSFER_EXP_COEFF = 0.5;
export const TRANSFER_EXP_RATE = 0.8;
// Bus-to-bus transfers that carry no penalty; the exponential starts at transfer FREE+1.
export const TRANSFER_FREE_COUNT = 2;

// Floor for any single edge cost. Keeps A* edge weights strictly positive; well above the
// worker's 1e-9 comparison epsilon and orders of magnitude below a typical edge (~0.1-1).
export const MIN_EDGE_COST = 1e-4;

export const AVAILABILITY_COST_COEFF = 0.75;

export const DEFAULT_MAX_BUS_TRANSFERS = 5;
