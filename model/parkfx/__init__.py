"""Numeric models of the fixed-point Park / inverse-Park core (docs/DESIGN.md).

    fixed         word formats, rha rounding, saturation, quantize / decode
    constants     sine ROM, CORDIC atan table, gain and start value
    config        Config (architecture + precision), manifest loader
    engines       integer LUT and CORDIC engine models (scalar and NumPy)
    datapath      integer product/sum/round/saturate datapath model
    core          park_int / park_int_vec: bit-exact oracles for the RTL
    float_oracle  park_float / park_float_vec: independent float64 reference
"""
from .config import DEFAULTS, Config, ManifestEntry, load_manifest, supported_configs
from .core import park_int, park_int_vec, trig_int, trig_int_vec
from .fixed import decode, quantize, quantize_clip
from .float_oracle import park_float, park_float_vec

__all__ = [
    "Config", "DEFAULTS", "ManifestEntry", "load_manifest", "supported_configs",
    "park_int", "park_int_vec", "trig_int", "trig_int_vec",
    "quantize", "quantize_clip", "decode",
    "park_float", "park_float_vec",
]
