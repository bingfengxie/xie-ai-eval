"""OTLP/HTTP ingestion: decode standard OTLP protobuf/JSON and expose a tiny
receiver that stores spans in the evaluation database."""

from .decoder import decode_otlp, encode_otlp_response
from .receiver import OtlpReceiver

__all__ = ["OtlpReceiver", "decode_otlp", "encode_otlp_response"]
