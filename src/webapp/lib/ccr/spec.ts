import specJson from "./spec.json";

/** Single source of truth shared with the Python analysis code (see CIL/src/ccr/spec.py). */
export const SPEC = specJson;
export type Spec = typeof specJson;
