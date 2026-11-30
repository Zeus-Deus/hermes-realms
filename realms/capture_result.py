"""Private capture artifacts; Hermes, not the plugin, chooses the image route."""
from contextlib import contextmanager, suppress
from dataclasses import dataclass
import asyncio
import base64
import json
from pathlib import Path
import tempfile

from hermes_constants import get_hermes_dir
from .setup_plan import confined


def _cache_directory(home):
    target = get_hermes_dir('cache/images', 'image_cache', home=home)
    # Validate each parent before creating or trusting a media file there.
    for parent in (target.parent, target):
        confined(home, parent).mkdir(mode=0o700, exist_ok=True)
        if parent.stat().st_mode & 0o022:
            raise PermissionError('Image cache is writable by other users')
    if target.stat().st_mode & 0o077:
        # A readable legacy cache may serve other tools. Don't chmod it.
        target = confined(home, target / 'realm-captures')
        target.mkdir(mode=0o700, exist_ok=True)
        if target.stat().st_mode & 0o077:
            raise PermissionError('Realm image cache is not private')
    return target


def _route():
    """Use the live turn (including /model), not only the persisted default."""
    from agent.auxiliary_client import scoped_runtime_main
    from agent.image_routing import decide_image_input_mode
    from hermes_cli.config import load_config_readonly
    from providers import routed_model_rejects_vision_tool_messages
    config = load_config_readonly()
    model_cfg = config.get('model', {})
    if isinstance(model_cfg, str):
        model_cfg = {'default': model_cfg}
    with scoped_runtime_main(None) as live:
        provider = (live.get('provider') or model_cfg.get('provider') or '').strip().lower()
        model = (live.get('model') or model_cfg.get('default') or '').strip()
        if decide_image_input_mode(provider, model, config) == 'text':
            return 'aux'
        if routed_model_rejects_vision_tool_messages(provider, model):
            return 'aux'
        if str((config.get('agent') or {}).get('image_input_mode', '')).strip().lower() == 'native':
            # Forced native bypasses the ordinary capability test. Do not send
            # to either model if the public API cannot attest tool-image support.
            probe = {**config, 'agent': {'image_input_mode': 'auto'}, 'auxiliary': {}}
            if decide_image_input_mode(provider, model, probe) != 'native':
                return None
        return 'native'


def _describe(path, prompt):
    from tools.vision_tools import vision_analyze_tool
    def run():
        # Same host entry point and arguments as stock computer_use. In
        # particular do not pin a model or allow an overridden tool handler.
        return asyncio.run(vision_analyze_tool(str(path), prompt))
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return run()
    from concurrent.futures import ThreadPoolExecutor
    from contextvars import copy_context
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(copy_context().run, run).result()


@dataclass(frozen=True)
class Capture:
    width: int
    height: int
    path: Path | None
    unchanged: bool
    verified_target: dict | None = None

    @classmethod
    def save(cls, home: Path, size: tuple[int, int], data: bytes, *, unchanged=False):
        """Keep the original in the profile's image cache, never at a driver-supplied path."""
        path = None
        try:
            directory = _cache_directory(home)
            with tempfile.NamedTemporaryFile(dir=directory, prefix='realm_computer_', suffix='.png', delete=False) as out:
                path = Path(out.name)
                out.write(data)
        except (ValueError, OSError):
            if path is not None:
                with suppress(OSError):
                    path.unlink(missing_ok=True)
            return cls(*size, None, False)
        # Stock keeps twenty captures. Never prune another tool's files.
        with suppress(OSError):
            others = sorted((p for p in directory.glob('realm_computer_*.png') if p != path),
                            key=lambda p: p.lstat().st_mtime_ns, reverse=True)
            for stale in others[19:]:
                stale.unlink(missing_ok=True)
        return cls(*size, path, unchanged)

    @contextmanager
    def preview(self, path: Path):
        # Stock limits auxiliary vision to a 1456px long edge. Keep the original for native viewing.
        if max(self.width, self.height) <= 1456:
            yield path, ''
            return
        from PIL import Image
        with Image.open(path) as image, tempfile.NamedTemporaryFile(
                dir=path.parent, prefix='realm_preview_', suffix='.png') as temp:
            image.thumbnail((1456, 1456))
            image.save(temp, format='PNG')
            temp.flush()
            yield Path(temp.name), f' Preview: {image.width}x{image.height}; scale coordinates to the original dimensions.'

    def deliver(self):
        summary = f'Private desktop: {self.width}x{self.height}.'
        meta: dict = {'width': self.width, 'height': self.height}
        if self.verified_target:
            meta['verified_target'] = self.verified_target
        if self.path is None:
            return {**meta, 'vision_unavailable': True, 'summary': summary + ' Could not securely save the screenshot; no image was sent.'}
        meta['screenshot_path'] = str(self.path)
        summary += f' Screenshot: {self.path}.'
        if self.unchanged:
            return {**meta, 'screen_unchanged': True, 'summary': summary + ' Same pixels as the previous capture. No new visual analysis.'}
        try:
            from tools.hosted_tool_policy import hosted_tool_refusal, host_feature_enabled
            from tools.registry import registry
            entry = registry.get_entry('vision_analyze')
            if (not entry or not registry.is_builtin(entry) or hosted_tool_refusal('vision_analyze')
                    or not host_feature_enabled('media_processing')):
                raise ValueError('Stock vision unavailable')
            route = _route()
            if route == 'native':
                image = base64.b64encode(self.path.read_bytes()).decode('ascii')
                return {'_multimodal': True, 'meta': meta,
                        'text_summary': summary + ' If this is all you received, the pixels are not visible; do not guess.',
                        'content': [{'type': 'text', 'text': summary},
                                    {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,' + image}}]}
            if route != 'aux':
                raise ValueError('No verified image route')
            with self.preview(self.path) as (path, note):
                result = _describe(path, 'Describe the visible windows, controls and text. '
                                   f'Use coordinates on the original {self.width}x{self.height} screen.{note}')
            parsed = json.loads(result) if isinstance(result, str) else {}
            analysis = parsed.get('analysis')
            # v0.23.5 labels an empty provider reply as success with this
            # stock diagnostic (possibly preceded by an image scale note).
            empty_report = 'There was a problem with the request and the image could not be analyzed.'
            if (parsed.get('success') is True and isinstance(analysis, str) and analysis.strip()
                    and not analysis.strip().endswith(empty_report)):
                return {**meta, 'summary': summary, 'vision_analysis': analysis,
                        'vision_analysis_routed_via': 'auxiliary.vision'}
        except Exception:
            # Failure results can contain provider diagnostics or echoed image
            # data. Never present those as screen content or retry on a new lane.
            pass
        return {**meta, 'vision_unavailable': True, 'summary': summary + ' No visual description available; do not guess coordinates or replay input.'}
