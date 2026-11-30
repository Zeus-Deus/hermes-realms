"""Find an installable release; the installer must still verify its signature."""
import json
import re
from urllib.error import HTTPError
from urllib.request import Request, urlopen

RELEASES = 'https://api.github.com/repos/omacom/omarchy/releases'
IMAGES = 'https://iso.omarchy.org'
STABLE = re.compile(r'v?((?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*))')


def _published(url, timeout):
    try:
        with urlopen(Request(url, method='HEAD'), timeout=timeout) as response:
            if response.status != 200:
                raise ValueError(f'Unexpected HTTP {response.status} for {url}')
            return True
    except HTTPError as exc:
        exc.close()
        if exc.code in (404, 410):
            return False
        raise


def newest_signed_release(*, releases=RELEASES, images=IMAGES, timeout=10):
    versions = set()
    for page in range(1, 101):
        url = f'{releases}?per_page=100&page={page}'
        with urlopen(Request(url, headers={'Accept': 'application/vnd.github+json'}), timeout=timeout) as response:
            if response.status != 200:
                raise ValueError('Unexpected HTTP response for Omarchy releases')
            records = json.loads(response.read(4 << 20))
        if not isinstance(records, list):
            raise ValueError('Invalid Omarchy release list')
        for row in records:
            if not (isinstance(row, dict) and isinstance(row.get('tag_name'), str)
                    and isinstance(row.get('draft'), bool) and isinstance(row.get('prerelease'), bool)):
                raise ValueError('Invalid Omarchy release metadata')
            match = STABLE.fullmatch(row['tag_name'])
            if match and not row['draft'] and not row['prerelease']:
                versions.add(match[1])
        if len(records) < 100:
            break
    else:
        raise ValueError('Too many Omarchy release pages to establish newest version')

    for version in sorted(versions, key=lambda v: tuple(map(int, v.split('.'))), reverse=True):
        iso = f'{images}/omarchy-{version}.iso'
        if _published(iso, timeout) and _published(iso + '.sig', timeout):
            return version
    raise ValueError('No stable Omarchy release with both an ISO and a signature was found')


if __name__ == '__main__':
    try:
        print(newest_signed_release())
    except (OSError, ValueError) as exc:
        raise SystemExit(f'Omarchy release discovery failed: {exc}') from None
