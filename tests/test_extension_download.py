from pathlib import Path
import json
root=Path(__file__).resolve().parents[1]
assert json.loads((root/'extension/manifest.json').read_text())['version']=='1.0.3'
assert 'href="/admin/extension"' in (root/'admin.html').read_text()
assert 'id="extensionVersion"' in (root/'extension/popup.html').read_text()
assert '@version      1.1.2' in (root/'tools/muse2api_cookie_importer.user.js').read_text()
print('PASS: extension version, version badge and download link')
