from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any


NODE_ID = "CG_ImageBatchCacher"
GATE_NODE_ID = "CG_ImageCacheMissGate"
DISPLAY_NAME = "Image Batch Cacher"
GATE_DISPLAY_NAME = "Image Cache Miss Gate"
CATEGORY = "Flow/Execution"
TYPE_CACHE_REF = "IMAGE_CACHE_REF"

DEFAULT_CACHE_DIR = "image_cache"
DEFAULT_CACHE_NAME = "stage_1"
DEFAULT_MODE = "load_or_save"
DEFAULT_SAVE_DTYPE = "float16"
VERSION = "0.6.1"
CACHE_STATUS_EVENT = "image_batch_cacher_status"

MODE_LOAD_OR_SAVE = "load_or_save"
MODE_REFRESH = "refresh"
MODE_SAVE_ONLY = "save_only"
MODE_LOAD_ONLY = "load_only"
CACHE_MODES = (MODE_LOAD_OR_SAVE, MODE_REFRESH, MODE_SAVE_ONLY, MODE_LOAD_ONLY)
SAVE_DTYPES = ("float16", "float32", "uint8")

_INVALID_PATH_CHARS = set('<>:"|?*\0')
_ROUTES_REGISTERED = False
_LOGGER = logging.getLogger("ComfyUI-ImageBatchCacher")


@dataclass(frozen=True)
class CacheLocation:
    root: Path
    path: Path

    @property
    def exists(self) -> bool:
        return self.path.is_file()


@dataclass(frozen=True)
class CacheResult:
    signal: Any
    images: Any

    def as_tuple(self) -> tuple[Any, Any]:
        return (self.signal, self.images)


@dataclass(frozen=True)
class GateResult:
    signal: Any
    cache_exists: bool
    cache_path: str

    def as_tuple(self) -> tuple[Any, bool, str]:
        return (self.signal, self.cache_exists, self.cache_path)


def make_cache_ref(cache_name: str | None, cache_dir: str | None = DEFAULT_CACHE_DIR) -> dict[str, str]:
    cache_name = str(cache_name or DEFAULT_CACHE_NAME).strip() or DEFAULT_CACHE_NAME
    cache_dir = str(cache_dir or DEFAULT_CACHE_DIR).strip() or DEFAULT_CACHE_DIR
    location = cache_location(cache_name, cache_dir)
    return {
        "cache_name": cache_name,
        "cache_dir": cache_dir,
        "cache_path": str(location.path),
    }


def resolve_cache_ref(cache_ref: Any) -> dict[str, str]:
    if not isinstance(cache_ref, dict):
        raise TypeError("Image cache reference is required.")

    return make_cache_ref(
        cache_ref.get("cache_name", DEFAULT_CACHE_NAME),
        cache_ref.get("cache_dir", DEFAULT_CACHE_DIR),
    )


def _prompt_node(prompt: Any, node_id: Any) -> dict[str, Any] | None:
    if not isinstance(prompt, dict):
        return None

    for key in (str(node_id), node_id):
        node = prompt.get(key)
        if isinstance(node, dict):
            return node

    try:
        node = prompt.get(int(node_id))
    except Exception:
        node = None
    return node if isinstance(node, dict) else None


def _node_input_value(node: dict[str, Any], name: str, default: Any = None) -> Any:
    inputs = node.get("inputs", {})
    if isinstance(inputs, dict):
        return inputs.get(name, default)
    return default


def resolve_cache_ref_input(cache_ref: Any, prompt: Any = None) -> dict[str, str]:
    if isinstance(cache_ref, dict):
        return resolve_cache_ref(cache_ref)

    if (
        isinstance(cache_ref, (list, tuple))
        and len(cache_ref) == 1
        and isinstance(cache_ref[0], (dict, list, tuple))
    ):
        return resolve_cache_ref_input(cache_ref[0], prompt)

    if isinstance(cache_ref, (list, tuple)) and cache_ref:
        node = _prompt_node(prompt, cache_ref[0])
        if node is None:
            raise ValueError(f"Could not resolve image cache reference from raw link: {cache_ref!r}")

        cache_name = _node_input_value(node, "cache_name", DEFAULT_CACHE_NAME)
        cache_dir = _node_input_value(node, "cache_dir", DEFAULT_CACHE_DIR)
        return make_cache_ref(cache_name, cache_dir)

    raise TypeError("Image cache reference is required.")


def resolve_cache_params(
    cache_ref: Any = None,
    cache_name: str | None = DEFAULT_CACHE_NAME,
    cache_dir: str | None = DEFAULT_CACHE_DIR,
) -> tuple[str, str]:
    if cache_ref is not None:
        ref = resolve_cache_ref(cache_ref)
        return ref["cache_name"], ref["cache_dir"]

    cache_name = str(cache_name or DEFAULT_CACHE_NAME).strip() or DEFAULT_CACHE_NAME
    cache_dir = str(cache_dir or DEFAULT_CACHE_DIR).strip() or DEFAULT_CACHE_DIR
    return cache_name, cache_dir


def normalize_mode(mode: str | None) -> str:
    mode = str(mode or DEFAULT_MODE).strip()
    if mode not in CACHE_MODES:
        raise ValueError(f"Unknown cache mode: {mode}")
    return mode


def normalize_save_dtype(save_dtype: str | None) -> str:
    save_dtype = str(save_dtype or DEFAULT_SAVE_DTYPE).strip()
    if save_dtype not in SAVE_DTYPES:
        raise ValueError(f"Unknown image cache dtype: {save_dtype}")
    return save_dtype


def _output_directory() -> Path:
    try:
        import folder_paths

        return Path(folder_paths.get_output_directory())
    except Exception:
        return Path(__file__).resolve().parent / ".cache"


def _safe_relative_path(value: str | None, default: str) -> Path:
    value = str(value or default).strip().replace("\\", "/")
    if not value:
        value = default
    if value.startswith("/") or value.startswith("~"):
        raise ValueError("Cache paths must be relative.")

    parts = []
    for raw_part in value.split("/"):
        part = raw_part.strip()
        if not part or part == ".":
            continue
        if part == "..":
            raise ValueError("Cache paths cannot contain '..'.")
        if any(char in _INVALID_PATH_CHARS for char in part):
            raise ValueError(f"Cache path contains an invalid character: {part}")
        parts.append(part)

    if not parts:
        parts = [default]
    return Path(*parts)


def _cache_name_path(cache_name: str | None) -> Path:
    name = _safe_relative_path(cache_name, DEFAULT_CACHE_NAME)
    if not str(name).endswith(".safetensors"):
        name = name.with_name(f"{name.name}.images.safetensors")
    return name


def cache_location(cache_name: str | None, cache_dir: str | None = DEFAULT_CACHE_DIR) -> CacheLocation:
    root = (_output_directory() / _safe_relative_path(cache_dir, DEFAULT_CACHE_DIR)).resolve()
    name = _cache_name_path(cache_name)
    path = (root / name).resolve()

    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ValueError("Cache path escapes the cache directory.") from exc

    return CacheLocation(root=root, path=path)


def cache_exists(cache_name: str | None, cache_dir: str | None = DEFAULT_CACHE_DIR) -> bool:
    return cache_location(cache_name, cache_dir).exists


def cache_status(cache_name: str | None, cache_dir: str | None = DEFAULT_CACHE_DIR) -> dict[str, Any]:
    cache_name, cache_dir = resolve_cache_params(None, cache_name, cache_dir)
    location = cache_location(cache_name, cache_dir)
    result: dict[str, Any] = {
        "cache_name": cache_name,
        "cache_dir": cache_dir,
        "exists": location.exists,
        "cache_path": str(location.path),
    }
    if location.exists:
        stat = location.path.stat()
        result["size"] = stat.st_size
        result["mtime_ns"] = stat.st_mtime_ns
    return result


def notify_cache_status(cache_name: str | None, cache_dir: str | None = DEFAULT_CACHE_DIR) -> None:
    try:
        from server import PromptServer

        PromptServer.instance.send_sync(
            CACHE_STATUS_EVENT,
            {"ok": True, **cache_status(cache_name, cache_dir)},
        )
    except Exception:
        _LOGGER.debug("[Image Batch Cacher] Could not send cache status update.", exc_info=True)


def cache_state_fingerprint(
    cache_name: str | None = DEFAULT_CACHE_NAME,
    cache_dir: str | None = DEFAULT_CACHE_DIR,
) -> str:
    try:
        location = cache_location(cache_name, cache_dir)
    except Exception as exc:
        return f"invalid:{exc}"

    if not location.exists:
        return f"{location.path}:missing"

    stat = location.path.stat()
    return f"{location.path}:{stat.st_size}:{stat.st_mtime_ns}"


def dependency_fingerprint(depends_on_cache: Any = None) -> str:
    if depends_on_cache is None:
        return ""

    try:
        ref = resolve_cache_ref(depends_on_cache)
    except Exception as exc:
        return f"invalid-dependency:{exc}"

    return cache_state_fingerprint(ref["cache_name"], ref["cache_dir"])


def _cache_metadata(path: Path) -> dict[str, str]:
    try:
        from safetensors import safe_open

        with safe_open(str(path), framework="pt", device="cpu") as handle:
            return dict(handle.metadata() or {})
    except Exception:
        return {}


def cache_is_valid(
    cache_name: str | None = DEFAULT_CACHE_NAME,
    cache_dir: str | None = DEFAULT_CACHE_DIR,
    depends_on_cache: Any = None,
) -> bool:
    location = cache_location(cache_name, cache_dir)
    if not location.exists:
        return False

    current_dependency = dependency_fingerprint(depends_on_cache)
    if not current_dependency:
        return True

    metadata = _cache_metadata(location.path)
    saved_dependency = metadata.get("depends_on_fingerprint")
    if saved_dependency:
        return saved_dependency == current_dependency

    try:
        dependency_ref = resolve_cache_ref(depends_on_cache)
        dependency_location = cache_location(dependency_ref["cache_name"], dependency_ref["cache_dir"])
    except Exception:
        return False

    if not dependency_location.exists:
        return False

    return location.path.stat().st_mtime_ns >= dependency_location.path.stat().st_mtime_ns


def cache_fingerprint(
    cache_name: str | None = DEFAULT_CACHE_NAME,
    cache_dir: str | None = DEFAULT_CACHE_DIR,
    mode: str | None = DEFAULT_MODE,
    save_dtype: str | None = DEFAULT_SAVE_DTYPE,
    depends_on_cache: Any = None,
) -> str:
    mode = normalize_mode(mode)
    save_dtype = normalize_save_dtype(save_dtype)
    state = cache_state_fingerprint(cache_name, cache_dir)
    dependency = dependency_fingerprint(depends_on_cache)
    try:
        valid = cache_is_valid(cache_name, cache_dir, depends_on_cache)
    except Exception as exc:
        return f"{mode}:{save_dtype}:{state}:dependency:{dependency}:invalid:{exc}"
    return f"{mode}:{save_dtype}:{state}:dependency:{dependency}:valid:{valid}"


def cache_ref_fingerprint(cache_ref: Any = None, prompt: Any = None) -> str:
    try:
        ref = resolve_cache_ref_input(cache_ref, prompt)
    except Exception as exc:
        return f"invalid-ref:{exc}"

    return cache_fingerprint(ref["cache_name"], ref["cache_dir"])


def needs_images(
    images: Any,
    cache_name: str | None = DEFAULT_CACHE_NAME,
    cache_dir: str | None = DEFAULT_CACHE_DIR,
    mode: str | None = DEFAULT_MODE,
    save_dtype: str | None = DEFAULT_SAVE_DTYPE,
    depends_on_cache: Any = None,
) -> bool:
    del save_dtype
    if images is not None:
        return False

    mode = normalize_mode(mode)
    if mode in {MODE_REFRESH, MODE_SAVE_ONLY}:
        return True
    if mode == MODE_LOAD_ONLY:
        return False
    return not cache_is_valid(cache_name, cache_dir, depends_on_cache)


def lazy_inputs_needed(
    images: Any,
    cache_name: str | None = DEFAULT_CACHE_NAME,
    cache_dir: str | None = DEFAULT_CACHE_DIR,
    mode: str | None = DEFAULT_MODE,
    save_dtype: str | None = DEFAULT_SAVE_DTYPE,
    cache_ref: Any = None,
    depends_on_cache: Any = None,
) -> list[str]:
    cache_name, cache_dir = resolve_cache_params(cache_ref, cache_name, cache_dir)
    needed = ["images"] if needs_images(images, cache_name, cache_dir, mode, save_dtype, depends_on_cache) else []
    location = cache_location(cache_name, cache_dir)
    valid = cache_is_valid(cache_name, cache_dir, depends_on_cache) if location.exists else False
    _LOGGER.info(
        "[Image Batch Cacher] %s cache=%s valid=%s mode=%s path=%s",
        "CACHE MISS needs images" if needed else "LAZY READY skips images request",
        location.exists,
        valid,
        normalize_mode(mode),
        location.path,
    )
    return needed


def _blocked_signal(message: str) -> Any:
    del message
    try:
        from comfy_execution.graph import ExecutionBlocker

        return ExecutionBlocker(None)
    except Exception:
        return None


def _torch_dtype(save_dtype: str):
    import torch

    if save_dtype == "float16":
        return torch.float16
    if save_dtype == "float32":
        return torch.float32
    if save_dtype == "uint8":
        return torch.uint8
    raise ValueError(f"Unknown image cache dtype: {save_dtype}")


def _save_torch_file(payload: dict[str, Any], path: Path, metadata: dict[str, str]) -> None:
    try:
        import comfy.utils

        comfy.utils.save_torch_file(payload, str(path), metadata=metadata)
        return
    except Exception:
        pass

    try:
        import safetensors.torch

        safetensors.torch.save_file(payload, str(path), metadata=metadata)
    except Exception as exc:
        raise RuntimeError("Could not save image cache file.") from exc


def save_images(
    images: Any,
    path: Path,
    cache_name: str,
    cache_dir: str,
    save_dtype: str,
    depends_on_cache: Any = None,
) -> None:
    save_dtype = normalize_save_dtype(save_dtype)
    if not hasattr(images, "detach"):
        raise TypeError("Image Batch Cacher expected an IMAGE tensor.")

    tensor = images.detach().cpu().contiguous()
    if len(tensor.shape) != 4 or tensor.shape[-1] not in (1, 3, 4):
        raise TypeError("Image Batch Cacher expected IMAGE shape [B, H, W, C].")

    if save_dtype == "uint8":
        tensor = tensor.clamp(0.0, 1.0).mul(255).round().to(_torch_dtype(save_dtype))
    else:
        tensor = tensor.to(_torch_dtype(save_dtype))

    path.parent.mkdir(parents=True, exist_ok=True)
    depends_on_fingerprint = dependency_fingerprint(depends_on_cache)
    _save_torch_file(
        {"image_tensor": tensor},
        path,
        metadata={
            "node": DISPLAY_NAME,
            "type": "COMFY_IMAGE_BATCH",
            "format": "BHWC",
            "range": "0..1",
            "saved_dtype": save_dtype,
            "cache_name": str(cache_name),
            "cache_dir": str(cache_dir),
            "depends_on_fingerprint": depends_on_fingerprint,
        },
    )
    _LOGGER.info(
        "[Image Batch Cacher] SAVED shape=%s dtype=%s path=%s",
        tuple(tensor.shape),
        tensor.dtype,
        path,
    )
    notify_cache_status(cache_name, cache_dir)


def load_images(path: Path) -> Any:
    try:
        import safetensors.torch
    except Exception as exc:
        raise RuntimeError("safetensors is required to load image cache files.") from exc

    data = safetensors.torch.load_file(str(path), device="cpu")
    if "image_tensor" not in data:
        raise ValueError(f"Invalid image cache file, missing image_tensor: {path}")

    tensor = data["image_tensor"]
    if str(tensor.dtype).endswith("uint8"):
        tensor = tensor.float() / 255.0
    else:
        tensor = tensor.float()
    tensor = tensor.clamp(0.0, 1.0)
    _LOGGER.info(
        "[Image Batch Cacher] LOADED shape=%s dtype=%s path=%s",
        tuple(tensor.shape),
        tensor.dtype,
        path,
    )
    return tensor


def cache_images(
    signal: Any,
    images: Any = None,
    cache_name: str | None = DEFAULT_CACHE_NAME,
    cache_dir: str | None = DEFAULT_CACHE_DIR,
    mode: str | None = DEFAULT_MODE,
    save_dtype: str | None = DEFAULT_SAVE_DTYPE,
    cache_ref: Any = None,
    depends_on_cache: Any = None,
) -> CacheResult:
    mode = normalize_mode(mode)
    save_dtype = normalize_save_dtype(save_dtype)
    cache_name, cache_dir = resolve_cache_params(cache_ref, cache_name, cache_dir)
    location = cache_location(cache_name, cache_dir)
    cache_valid = cache_is_valid(cache_name, cache_dir, depends_on_cache)

    if mode in {MODE_LOAD_OR_SAVE, MODE_LOAD_ONLY} and cache_valid:
        _LOGGER.info("[Image Batch Cacher] CACHE HIT path=%s", location.path)
        return CacheResult(
            signal=_blocked_signal("Image cache hit."),
            images=load_images(location.path),
        )

    if mode == MODE_LOAD_ONLY:
        if location.exists:
            raise ValueError(f"Image cache is stale because its dependency changed: {location.path}")
        raise FileNotFoundError(f"Image cache does not exist: {location.path}")

    if images is None:
        raise ValueError("Images input is required when the cache is missing or refresh/save mode is selected.")

    _LOGGER.info(
        "[Image Batch Cacher] %s saving path=%s",
        "CACHE STALE" if location.exists else "CACHE MISS",
        location.path,
    )
    save_images(images, location.path, cache_name, cache_dir, save_dtype, depends_on_cache)
    return CacheResult(signal=signal, images=images)


def gate_signal(
    signal: Any,
    cache_name: str | None = DEFAULT_CACHE_NAME,
    cache_dir: str | None = DEFAULT_CACHE_DIR,
    cache_ref: Any = None,
    depends_on_cache: Any = None,
) -> GateResult:
    cache_name, cache_dir = resolve_cache_params(cache_ref, cache_name, cache_dir)
    location = cache_location(cache_name, cache_dir)
    exists = location.exists
    valid = cache_is_valid(cache_name, cache_dir, depends_on_cache) if exists else False
    _LOGGER.info(
        "[Image Cache Miss Gate] %s path=%s",
        "HIT blocks signal" if valid else ("STALE passes signal" if exists else "MISS passes signal"),
        location.path,
    )
    return GateResult(
        signal=_blocked_signal("Image cache hit.") if valid else signal,
        cache_exists=valid,
        cache_path=str(location.path),
    )


def gate_signal_by_ref(signal: Any, cache_ref: Any, prompt: Any = None) -> GateResult:
    ref = resolve_cache_ref_input(cache_ref, prompt)
    return gate_signal(signal, cache_ref=ref)


def delete_cache(cache_name: str | None, cache_dir: str | None = DEFAULT_CACHE_DIR) -> dict[str, Any]:
    location = cache_location(cache_name, cache_dir)
    existed = location.exists
    if existed:
        location.path.unlink()
        _LOGGER.info("[Image Batch Cacher] DELETED path=%s", location.path)
    else:
        _LOGGER.info("[Image Batch Cacher] DELETE skipped missing path=%s", location.path)

    notify_cache_status(cache_name, cache_dir)

    return {
        "deleted": existed,
        "existed": existed,
        "cache_path": str(location.path),
    }


def _cache_specs(payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw_specs = payload.get("caches", [])
    if not isinstance(raw_specs, list):
        raise ValueError("caches must be a list.")

    specs = []
    seen = set()
    for raw_spec in raw_specs:
        if not isinstance(raw_spec, dict):
            continue

        cache_name = raw_spec.get("cache_name", DEFAULT_CACHE_NAME)
        cache_dir = raw_spec.get("cache_dir", DEFAULT_CACHE_DIR)
        location = cache_location(cache_name, cache_dir)
        key = str(location.path)
        if key in seen:
            continue

        seen.add(key)
        specs.append({"cache_name": cache_name, "cache_dir": cache_dir, "cache_path": key})

    return specs


def batch_cache_status(payload: dict[str, Any]) -> dict[str, Any]:
    statuses = [cache_status(spec["cache_name"], spec["cache_dir"]) for spec in _cache_specs(payload)]
    return {
        "statuses": statuses,
        "count": len(statuses),
        "existing": sum(1 for status in statuses if status["exists"]),
    }


def delete_caches(payload: dict[str, Any]) -> dict[str, Any]:
    results = [delete_cache(spec["cache_name"], spec["cache_dir"]) for spec in _cache_specs(payload)]
    deleted = sum(1 for result in results if result["deleted"])
    return {
        "deleted": deleted,
        "count": len(results),
        "results": results,
    }


def register_routes() -> None:
    global _ROUTES_REGISTERED
    if _ROUTES_REGISTERED:
        return

    _LOGGER.info("[Image Batch Cacher] Loaded version %s", VERSION)

    try:
        from aiohttp import web
        from server import PromptServer
    except Exception:
        return

    async def delete_image_cache(request):
        try:
            try:
                payload = await request.json()
            except Exception:
                payload = dict(request.query)

            result = delete_cache(
                payload.get("cache_name", DEFAULT_CACHE_NAME),
                payload.get("cache_dir", DEFAULT_CACHE_DIR),
            )
            return web.json_response({"ok": True, **result})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def image_cache_status(request):
        try:
            result = cache_status(
                request.query.get("cache_name", DEFAULT_CACHE_NAME),
                request.query.get("cache_dir", DEFAULT_CACHE_DIR),
            )
            return web.json_response({"ok": True, **result})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def batch_image_cache_status(request):
        try:
            payload = await request.json()
            return web.json_response({"ok": True, **batch_cache_status(payload)})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    async def delete_image_caches(request):
        try:
            payload = await request.json()
            result = delete_caches(payload)
            return web.json_response({"ok": True, **result})
        except Exception as exc:
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

    routes = PromptServer.instance.routes
    try:
        routes.post("/image_batch_cacher/delete")(delete_image_cache)
        routes.post("/image_batch_cacher/delete_all")(delete_image_caches)
        routes.get("/image_batch_cacher/status")(image_cache_status)
        routes.post("/image_batch_cacher/status_all")(batch_image_cache_status)
    except RuntimeError:
        pass

    _ROUTES_REGISTERED = True
