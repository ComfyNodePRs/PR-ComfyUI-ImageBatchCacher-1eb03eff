from .core import (
    CACHE_MODES,
    CATEGORY,
    DEFAULT_CACHE_DIR,
    DEFAULT_CACHE_NAME,
    DEFAULT_MODE,
    DEFAULT_SAVE_DTYPE,
    DISPLAY_NAME,
    GATE_DISPLAY_NAME,
    GATE_NODE_ID,
    NODE_ID,
    SAVE_DTYPES,
    TYPE_CACHE_REF,
    cache_fingerprint,
    cache_images,
    gate_signal,
    lazy_inputs_needed,
    make_cache_ref,
)


class AnyType(str):
    def __ne__(self, _value):
        return False


ANY_TYPE = AnyType("*")
CACHE_REF = TYPE_CACHE_REF


class ImageBatchCacher:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "signal": (ANY_TYPE,),
                "images": ("IMAGE", {"lazy": True}),
                "cache_name": ("STRING", {"default": DEFAULT_CACHE_NAME, "multiline": False}),
                "cache_dir": ("STRING", {"default": DEFAULT_CACHE_DIR, "multiline": False}),
                "mode": (list(CACHE_MODES), {"default": DEFAULT_MODE}),
                "save_dtype": (list(SAVE_DTYPES), {"default": DEFAULT_SAVE_DTYPE}),
            },
            "optional": {
                "depends_on_cache": (CACHE_REF,),
            },
        }

    RETURN_TYPES = (ANY_TYPE, "IMAGE", CACHE_REF)
    RETURN_NAMES = ("signal", "images", "cache_ref")
    FUNCTION = "cache"
    CATEGORY = CATEGORY
    DESCRIPTION = "Loads cached image batches when present; otherwise passes the signal, evaluates images, saves them, and passes them through."
    SEARCH_ALIASES = ["cache image", "cache images", "cache video", "image batch cache", "wan cache"]

    def check_lazy_status(
        self,
        signal=None,
        images=None,
        cache_name=DEFAULT_CACHE_NAME,
        cache_dir=DEFAULT_CACHE_DIR,
        mode=DEFAULT_MODE,
        save_dtype=DEFAULT_SAVE_DTYPE,
        depends_on_cache=None,
    ):
        del signal
        return lazy_inputs_needed(images, cache_name, cache_dir, mode, save_dtype, depends_on_cache=depends_on_cache)

    def cache(
        self,
        signal,
        images=None,
        cache_name=DEFAULT_CACHE_NAME,
        cache_dir=DEFAULT_CACHE_DIR,
        mode=DEFAULT_MODE,
        save_dtype=DEFAULT_SAVE_DTYPE,
        depends_on_cache=None,
    ):
        result = cache_images(signal, images, cache_name, cache_dir, mode, save_dtype, depends_on_cache=depends_on_cache)
        return (result.signal, result.images, make_cache_ref(cache_name, cache_dir))

    @classmethod
    def IS_CHANGED(
        cls,
        signal=None,
        images=None,
        cache_name=DEFAULT_CACHE_NAME,
        cache_dir=DEFAULT_CACHE_DIR,
        mode=DEFAULT_MODE,
        save_dtype=DEFAULT_SAVE_DTYPE,
        depends_on_cache=None,
    ):
        del signal, images
        return cache_fingerprint(cache_name, cache_dir, mode, save_dtype, depends_on_cache)


class ImageCacheMissGate:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "signal": (ANY_TYPE,),
                "cache_name": ("STRING", {"default": DEFAULT_CACHE_NAME, "multiline": False}),
                "cache_dir": ("STRING", {"default": DEFAULT_CACHE_DIR, "multiline": False}),
            },
            "optional": {
                "depends_on_cache": (CACHE_REF,),
            },
        }

    RETURN_TYPES = (ANY_TYPE,)
    RETURN_NAMES = ("signal",)
    FUNCTION = "gate"
    CATEGORY = CATEGORY
    DESCRIPTION = "Passes signal only when the named image cache is missing or stale; blocks it when the cache exists and its dependency still matches."
    SEARCH_ALIASES = ["cache miss gate", "image cache gate", "skip if cached"]

    def gate(self, signal, cache_name=DEFAULT_CACHE_NAME, cache_dir=DEFAULT_CACHE_DIR, depends_on_cache=None):
        return (gate_signal(signal, cache_name, cache_dir, depends_on_cache=depends_on_cache).signal,)

    @classmethod
    def IS_CHANGED(
        cls,
        signal=None,
        cache_name=DEFAULT_CACHE_NAME,
        cache_dir=DEFAULT_CACHE_DIR,
        depends_on_cache=None,
    ):
        del signal
        return cache_fingerprint(cache_name, cache_dir, depends_on_cache=depends_on_cache)


NODE_CLASS_MAPPINGS = {
    NODE_ID: ImageBatchCacher,
    GATE_NODE_ID: ImageCacheMissGate,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    NODE_ID: DISPLAY_NAME,
    GATE_NODE_ID: GATE_DISPLAY_NAME,
}
