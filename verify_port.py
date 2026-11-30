"""Run the generated port's ten offline tests in a disposable app layout."""
from pathlib import Path
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parent
with tempfile.TemporaryDirectory(prefix='labcluster-port-') as directory:
    work = Path(directory)
    shutil.copytree(root / 'original-app', work / 'original')
    shutil.copytree(root / 'ported-app', work / 'ported-app')
    environment = dict(os.environ, PYTHONDONTWRITEBYTECODE='1',
        PYTHONPATH=os.pathsep.join([str(root / 'framework/src'), str(work / 'ported-app')]))
    result = subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover',
        '-s', 'policy_port', '-p', 'test_port.py', '-t', '.', '-v'],
        cwd=work / 'ported-app', env=environment, text=True, capture_output=True, timeout=600)
    output = (result.stdout + result.stderr).replace(str(work), '<TEST_WORKSPACE>')
    output = re.sub(r'/home/[^/\s"\']+(?:/Agent)?', '<WORKSPACE>', output)
    (root / 'evidence/port-tests.log').write_text(output)
    if (work / 'ported-app/policy_port/trajectories.json').exists():
        shutil.copy2(work / 'ported-app/policy_port/trajectories.json', root / 'evidence/port-tests-trajectories.json')
    (root / 'evidence/port-tests.json').write_text(json.dumps(dict(
        passed=result.returncode == 0, returnCode=result.returncode,
        offline=True, modelCalls=0, log='evidence/port-tests.log'), indent=2) + '\n')
    print(output)
    raise SystemExit(result.returncode)
