#!/usr/bin/env python3
"""Build our optional Android helper using already-installed SDK/JDK tools only.

No downloads, global installs or device operations. Signing key stays in output_dir.
"""
import argparse
import os
from pathlib import Path
import subprocess
import zipfile


def build(sdk, jdk, output_dir, fixture=False):
    sdk, jdk, output_dir = Path(sdk), Path(jdk), Path(output_dir)
    source = Path(__file__).resolve().parent
    tools = sorted((sdk / 'build-tools').glob('*'), key=lambda p: tuple(int(n) if n.isdigit() else 0 for n in p.name.split('.')), reverse=True)
    platforms = sorted((sdk / 'platforms').glob('android-*'), key=lambda p: tuple(int(n) if n.isdigit() else 0 for n in p.name[8:].split('.')), reverse=True)
    if not tools or not platforms:
        raise RuntimeError('Installed SDK build-tools and Android platform required; no downloads attempted')
    tools = tools[0]
    android_jar = platforms[0] / 'android.jar'
    output_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(output_dir, 0o700)
    classes = output_dir / 'classes'
    dex = output_dir / 'dex'
    classes.mkdir(exist_ok=True)
    dex.mkdir(exist_ok=True)
    environment = dict(os.environ, JAVA_HOME=str(jdk))
    environment['PATH'] = str(jdk / 'bin') + os.pathsep + environment.get('PATH', '')
    def call(argv):
        log_path = output_dir / 'build.log'
        with log_path.open('ab') as log:
            try:
                subprocess.run(list(map(str, argv)), check=True, timeout=120, env=environment,
                               stdout=log, stderr=log)
            except subprocess.SubprocessError as error:
                raise RuntimeError('Android helper build failed in ' + Path(argv[0]).name + '; inspect ' + str(log_path)) from error
    call([jdk/'bin/javac', '--release', '8', '-classpath', android_jar, '-d', classes, *source.glob('src/dev/apppilot/helper/*.java')])
    call([tools/'d8', '--min-api', '26', '--lib', android_jar, '--output', dex, *classes.rglob('*.class')])
    unsigned, aligned, apk = (output_dir / name for name in ('unsigned.apk', 'aligned.apk', 'app-pilot-fixture.apk' if fixture else 'app-pilot-helper.apk'))
    call([tools/'aapt2', 'link', '-I', android_jar, '--manifest', source/('FixtureManifest.xml' if fixture else 'AndroidManifest.xml'), '-o', unsigned])
    with zipfile.ZipFile(unsigned, 'a') as archive:
        archive.write(dex/'classes.dex', 'classes.dex')
    call([tools/'zipalign', '-f', '4', unsigned, aligned])
    keystore = output_dir / 'helper.keystore'
    # This locally-generated development key is not an application-production key.
    if not keystore.exists():
        call([jdk/'bin/keytool', '-genkeypair', '-keystore', keystore, '-storepass', 'apppilot-dev', '-keypass', 'apppilot-dev', '-alias', 'helper', '-dname', 'CN=AppPilot local development', '-keyalg', 'RSA', '-validity', '3650'])
        os.chmod(keystore, 0o600)
    call([tools/'apksigner', 'sign', '--ks', keystore, '--ks-key-alias', 'helper', '--ks-pass', 'pass:apppilot-dev', '--key-pass', 'pass:apppilot-dev', '--out', apk, aligned])
    call([tools/'apksigner', 'verify', apk])
    return apk


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sdk', required=True)
    parser.add_argument('--jdk', required=True)
    parser.add_argument('--output-dir', required=True)
    parser.add_argument('--fixture', action='store_true', help='Build isolated disposable fixture APK instead of helper')
    args = parser.parse_args()
    print(build(args.sdk, args.jdk, args.output_dir, args.fixture))
