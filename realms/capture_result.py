"""Private capture artifacts; Hermes, not the plugin, chooses the image route."""
from contextlib import contextmanager, suppress
from dataclasses import dataclass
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
        # Stock limits auxiliary vision to a 1456px long edge. The public tool
        # chooses its route internally, so bound the input on both lanes.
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

    def deliver(self, dispatch, *, session_id, task_id):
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
            # dispatch_tool is public. Do not select a provider, force an aux
            # task, or call the stock computer tool (it controls another device).
            from tools.registry import registry
            entry = registry.get_entry('vision_analyze')
            if (not entry or not registry.is_builtin(entry) or not callable(dispatch)
                    or registry.get_entry('vision_analyze', scope=registry.current_scope_key()) is not entry):
                raise ValueError('Stock vision tool unavailable')
            with self.preview(self.path) as (path, note):
                result = dispatch('vision_analyze', {
                    'image_url': str(path), 'question': 'Describe the visible windows, controls and text. '
                    f'Use coordinates on the original {self.width}x{self.height} screen.{note}'},
                    session_id=session_id, task_id=task_id)
            if isinstance(result, dict) and result.get('_multimodal') is True:
                # Preserve native-vision resize notes and the actual image blocks.
                text = summary + note
                return {**result, 'meta': meta, 'text_summary': text + ' If this is all you received, the pixels are not visible; do not guess.',
                        'content': [{'type': 'text', 'text': text}, *result['content']]}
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
