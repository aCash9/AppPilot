#!/usr/bin/env python3
"""Generate an original, package-free Xcode app + UI test project; never builds/installs."""
import argparse
from pathlib import Path
import shutil


def generate(destination):
    destination = Path(destination).resolve()
    if destination.exists() and any(destination.iterdir()):
        raise SystemExit('Refusing to overwrite nonempty output directory: ' + str(destination))
    project = destination / 'AppPilot.xcodeproj'
    project.mkdir(parents=True, exist_ok=True)
    for name in ('QAHost.swift', 'AppPilotTests.swift', 'QAHost-Info.plist'):
        target = destination / name
        if target.exists():
            raise SystemExit('Refusing to overwrite ' + str(target))
        shutil.copyfile(Path(__file__).parent / name, target)
    objects = []
    def add(number, body):
        key = f'{number:024X}'
        objects.append(f'{key} = {{{body}}};')
        return key
    def key(number):
        return f'{number:024X}'
    add(1, f'isa = PBXProject; buildConfigurationList = {key(30)}; compatibilityVersion = "Xcode 14.0"; developmentRegion = en; knownRegions = (en, Base); mainGroup = {key(2)}; productRefGroup = {key(3)}; projectDirPath = ""; projectRoot = ""; targets = ({key(10)}, {key(11)}); attributes = {{LastUpgradeCheck = 1600; TargetAttributes = {{{key(11)} = {{TestTargetID = {key(10)};}};}};}};')
    add(2, f'isa = PBXGroup; children = ({key(4)}, {key(5)}, {key(3)}); sourceTree = "<group>";')
    add(3, f'isa = PBXGroup; children = ({key(6)}, {key(7)}); name = Products; sourceTree = "<group>";')
    for n, path in ((4, 'QAHost.swift'), (5, 'AppPilotTests.swift')):
        add(n, f'isa = PBXFileReference; lastKnownFileType = sourcecode.swift; path = {path}; sourceTree = "<group>";')
    for n, path, kind in ((6, 'QAHost.app', 'wrapper.application'), (7, 'AppPilotTests.xctest', 'wrapper.cfbundle')):
        add(n, f'isa = PBXFileReference; explicitFileType = {kind}; path = {path}; sourceTree = BUILT_PRODUCTS_DIR;')
    add(8, f'isa = PBXBuildFile; fileRef = {key(4)};')
    add(9, f'isa = PBXBuildFile; fileRef = {key(5)};')
    add(10, f'isa = PBXNativeTarget; buildConfigurationList = {key(31)}; buildPhases = ({key(12)}, {key(14)}); buildRules = (); dependencies = (); name = QAHost; productName = QAHost; productReference = {key(6)}; productType = "com.apple.product-type.application";')
    add(11, f'isa = PBXNativeTarget; buildConfigurationList = {key(32)}; buildPhases = ({key(13)}, {key(15)}); buildRules = (); dependencies = ({key(17)}); name = AppPilotTests; productName = AppPilotTests; productReference = {key(7)}; productType = "com.apple.product-type.bundle.ui-testing";')
    for n, file in ((12, 8), (13, 9)):
        add(n, f'isa = PBXSourcesBuildPhase; buildActionMask = 2147483647; files = ({key(file)}); runOnlyForDeploymentPostprocessing = 0;')
    for n in (14, 15):
        add(n, 'isa = PBXFrameworksBuildPhase; buildActionMask = 2147483647; files = (); runOnlyForDeploymentPostprocessing = 0;')
    add(16, f'isa = PBXContainerItemProxy; containerPortal = {key(1)}; proxyType = 1; remoteGlobalIDString = {key(10)}; remoteInfo = QAHost;')
    add(17, f'isa = PBXTargetDependency; target = {key(10)}; targetProxy = {key(16)};')
    common = 'SDKROOT = iphoneos; IPHONEOS_DEPLOYMENT_TARGET = 17.0; SWIFT_VERSION = 5.0; CLANG_ENABLE_MODULES = YES;'
    add(20, f'isa = XCBuildConfiguration; name = Debug; buildSettings = {{{common}}};')
    add(21, 'isa = XCBuildConfiguration; name = Debug; buildSettings = {PRODUCT_NAME = "$(TARGET_NAME)"; PRODUCT_BUNDLE_IDENTIFIER = org.apppilot.host; GENERATE_INFOPLIST_FILE = YES; INFOPLIST_FILE = "QAHost-Info.plist"; CURRENT_PROJECT_VERSION = 1; MARKETING_VERSION = 1.0; INFOPLIST_KEY_CFBundleVersion = 1; INFOPLIST_KEY_CFBundleShortVersionString = 1.0; INFOPLIST_KEY_UILaunchScreen_Generation = YES; TARGETED_DEVICE_FAMILY = "1,2"; CODE_SIGN_STYLE = Automatic;};')
    add(22, 'isa = XCBuildConfiguration; name = Debug; buildSettings = {PRODUCT_NAME = "$(TARGET_NAME)"; PRODUCT_BUNDLE_IDENTIFIER = org.apppilot.tests; GENERATE_INFOPLIST_FILE = YES; TEST_TARGET_NAME = QAHost; TARGETED_DEVICE_FAMILY = "1,2"; CODE_SIGN_STYLE = Automatic;};')
    for n, config in ((30, 20), (31, 21), (32, 22)):
        add(n, f'isa = XCConfigurationList; buildConfigurations = ({key(config)}); defaultConfigurationIsVisible = 0; defaultConfigurationName = Debug;')
    (project / 'project.pbxproj').write_text('// !$*UTF8*$!\n{archiveVersion = 1; classes = {}; objectVersion = 56; objects = {\n' + '\n'.join(objects) + f'\n}}; rootObject = {key(1)};}}\n')
    scheme = project / 'xcshareddata/xcschemes/AppPilot.xcscheme'
    scheme.parent.mkdir(parents=True)
    def reference(n, name, product):
        return f'<BuildableReference BuildableIdentifier="primary" BlueprintIdentifier="{key(n)}" BuildableName="{product}" BlueprintName="{name}" ReferencedContainer="container:AppPilot.xcodeproj"/>'
    scheme.write_text('<?xml version="1.0" encoding="UTF-8"?><Scheme LastUpgradeVersion="1600" version="1.3"><BuildAction parallelizeBuildables="YES" buildImplicitDependencies="YES"><BuildActionEntries><BuildActionEntry buildForTesting="YES" buildForRunning="YES" buildForProfiling="NO" buildForArchiving="NO" buildForAnalyzing="YES">' + reference(10, 'QAHost', 'QAHost.app') + '</BuildActionEntry><BuildActionEntry buildForTesting="YES" buildForRunning="NO" buildForProfiling="NO" buildForArchiving="NO" buildForAnalyzing="YES">' + reference(11, 'AppPilotTests', 'AppPilotTests.xctest') + '</BuildActionEntry></BuildActionEntries></BuildAction><TestAction buildConfiguration="Debug" selectedDebuggerIdentifier="Xcode.DebuggerFoundation.Debugger.LLDB" selectedLauncherIdentifier="Xcode.IDEFoundation.Launcher.LLDB" shouldUseLaunchSchemeArgsEnv="YES"><Testables><TestableReference skipped="NO">' + reference(11, 'AppPilotTests', 'AppPilotTests.xctest') + '</TestableReference></Testables></TestAction></Scheme>')
    return project


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, help='New writable directory for generated project')
    print(generate(parser.parse_args().output))
