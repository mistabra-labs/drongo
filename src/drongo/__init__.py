"""drongo — direct georeferencing for drone video."""
from .camera import CameraModel, Intrinsics
from .frames import FlatGround, GroundModel, LocalFrame
from .parallax import FixedPointFit, chi2_red_quantile, fit_fixed_point, rays_from
from .geometry import Footprint, FrameGeometry, apply_h, relative_homography, rotation_world_from_cam
from .provider import PoseEstimate, PoseProvider, TelemetryPoseProvider
from .telemetry import DjiSrtReader, TelemetryReader, TelemetryTrack, open_telemetry, write_dji_srt
from .dji_embedded import DjiEmbeddedReader, DjiPacketDecoder, iter_dji_packets
from .gis.crs import utm_crs_for
from .types import PoseSample, PoseSigma, TelemetrySourceKind, lerp_angle_deg, wrap_deg

__version__ = "0.3.0.dev0"

__all__ = [
    "CameraModel", "Intrinsics", "FlatGround", "GroundModel", "LocalFrame",
    "FixedPointFit", "chi2_red_quantile", "fit_fixed_point", "rays_from",
    "Footprint", "FrameGeometry", "apply_h", "relative_homography", "rotation_world_from_cam",
    "PoseEstimate", "PoseProvider", "TelemetryPoseProvider",
    "DjiSrtReader", "DjiEmbeddedReader", "DjiPacketDecoder", "iter_dji_packets", "TelemetryReader", "TelemetryTrack", "open_telemetry", "write_dji_srt",
    "utm_crs_for",
    "PoseSample", "PoseSigma", "TelemetrySourceKind", "lerp_angle_deg", "wrap_deg",
]
