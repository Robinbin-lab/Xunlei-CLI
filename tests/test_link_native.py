"""Compile the production helper, but run only a synthetic AX backend."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SOURCE = Path(__file__).resolve().parents[1] / 'native/link-helper.m'
REQUEST = {'url': 'magnet:?' + 'xt=urn:btih:' + 'a' * 40 + '&xl=1', 'directory': '/synthetic/test/新 目录'}
FIXTURE = r'''
#define BACKGROUND_LINK_FIXTURE 1
#include "link-helper.m"
static NSMutableDictionary *window, *picker, *area, *chooser, *download, *create;
static NSString *scenario;
static BOOL is(NSString *s) { return [s isEqual:scenario]; }
static id node(NSString *role, NSString *title, NSString *identifier) {
    return [@{@"AXRole":role, @"AXTitle":title, @"AXIdentifier":identifier,
              @"AXEnabled":@YES, @"AXChildren":@[], @"AXValue":@""} mutableCopy];
}
static id attr(id object, NSString *key) { return object[key]; }
static NSString *setting;
static id pref(NSString *key) {
    if (exact(key, @"savePathOption")) return @(is(@"recent") ? 0 : 1);
    return setting;
}
static BOOL setDirectory(NSString *path) {
    BOOL restoring = exact(path, original);
    fputs(restoring ? "restore " : "set ", stderr);
    if (is(@"restore_error") && restoring) return NO;
    setting = path;
    return !is(@"write_pref_error") || restoring;
}
static BOOL prepare(void) {
    scenario = NSProcessInfo.processInfo.environment[@"SCENARIO"];
    app = node(@"AXApplication", @"", @"");
    create = node(@"AXMenuItem", taskTitle, is(@"wrong_menu") ? @"wrong" : @"_NS:69");
    id menu = node(@"AXMenu", @"", @"");
    menu[@"AXChildren"] = @[create];
    app[@"AXMenuBar"] = @{@"AXChildren":@[@{@"AXChildren":@[menu]}]};
    window = node(@"AXWindow", taskTitle, @""); window[@"AXSubrole"] = @"AXDialog";
    picker = node(@"AXPopUpButton", @"", @"_NS:40");
    setting = is(@"current") ? @"/synthetic/test/新 目录" : @"/other/新 目录";
    area = node(@"AXTextArea", @"", is(@"wrong_field") ? @"other" : @"_NS:254");
    id group = node(@"AXGroup", @"", @"_NS:246"), scroll = node(@"AXScrollArea", @"", @"_NS:250");
    group[@"AXChildren"] = @[scroll];
    scroll[@"AXChildren"] = is(@"duplicate_field") ? @[area, area] : @[area];
    if (is(@"prefilled")) area[@"AXValue"] = @"other";
    id local = node(@"AXCheckBox", @"", @"_NS:15"); local[@"AXValue"] = @1;
    id cloud = node(@"AXCheckBox", @"", @"_NS:79"); cloud[@"AXValue"] = @(is(@"cloud"));
    chooser = node(@"AXButton", @"选择本地目录", @"_NS:65"); download = node(@"AXButton", @"立即下载", @"_NS:311");
    download[@"AXEnabled"] = @NO;
    window[@"AXChildren"] = @[picker, group, local, cloud, chooser, download];
    app[@"AXWindows"] = is(@"existing") ? @[window] : @[];
    return YES;
}
static void pauseRead(void) {
    if (bound && is(@"delayed")) download[@"AXEnabled"] = @YES;
}
static BOOL safe(void) {
    NSMutableDictionary *s = [@{@"kCGSSessionOnConsoleKey":@YES, @"kCGSessionLoginDoneKey":@YES} mutableCopy];
    if (is(@"off_console")) s[@"kCGSSessionOnConsoleKey"] = @NO;
    if (is(@"login")) s[@"kCGSessionLoginDoneKey"] = @NO;
    if (is(@"locked") || (is(@"late_lock") && bound)) s[@"CGSSessionScreenIsLocked"] = @YES;
    pid_t current = is(@"no_workspace") ? 0 : (is(@"thunder") || is(@"both")) ? 42 : (bound ? 101 : 100);
    if (is(@"after_menu") && newMenuAttempted) current = 42;
    id ax = is(@"no_ax") ? nil : @([scenario hasPrefix:@"ax_"] || is(@"both") || (is(@"after_menu") && newMenuAttempted));
    pid_t focused = is(@"ax_stale") ? current : is(@"ax_split") ? 77 :
        is(@"ax_keyboard") || (is(@"ax_late") && bound) ? 42 : is(@"ax_late") ? current : 0;
    if (!failure) failure = guardReason(is(@"no_session") ? nil : s, is(@"exit") ? 0 : 42,
                                         current, ax, is(@"switch") && bound, focused, is(@"active"));
    return !failure;
}
static BOOL action(id object, NSString *name) {
    newMenuAttempted = YES;
    if (!exact(name, @"AXPress")) abort();
    if (object == create) {
        fputs("new ", stderr);
        if (is(@"failed_menu")) return NO;
        if (!is(@"no_window")) app[@"AXWindows"] = @[window];
        picker[@"AXHelp"] = is(@"mismatch") ? original : setting;
        if (is(@"external")) setting = @"/user-choice";
    } else if (object == download) {
        fputs("press ", stderr); if (is(@"lost_reply")) return NO;
        if (!is(@"followup")) app[@"AXWindows"] = @[];
    } else abort();
    return YES;
}
static BOOL writeValue(id object, NSString *value, BOOL resource) {
    if (resource) {
        if (object != area || !exact(setting, original)) abort();
        bound = YES; fputs("bind ", stderr);
        download[@"AXEnabled"] = @(!is(@"delayed") && !is(@"unparsed"));
        if (is(@"write_error")) return NO;
    } else abort();
    object[@"AXValue"] = is(resource ? @"wrong_url" : @"wrong_path") ? @"wrong" : value;
    if (is(@"changed")) area[@"AXValue"] = @"user edit";
    if (is(@"drift")) picker[@"AXHelp"] = @"/changed";
    return YES;
}
'''


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('clang'), 'macOS SDK required')
class NativeBridge(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.fixture = Path(tmp.name) / 'offline'
        flags = ['clang', '-Wall', '-Wextra', '-Werror', '-fobjc-arc', '-framework', 'AppKit',
                 '-framework', 'ApplicationServices']
        subprocess.run(flags + [SOURCE, '-o', Path(tmp.name) / 'never-run'], check=True)
        subprocess.run(flags + ['-I', SOURCE.parent, '-x', 'objective-c', '-', '-o', cls.fixture],
                       input=FIXTURE, text=True, check=True)

    def check(self, scenario, result, actions, request=REQUEST):
        if isinstance(request, dict):
            request = dict(request, original=REQUEST['directory'] if scenario == 'current' else '/other/新 目录')
        p = subprocess.run([self.fixture], input=json.dumps(request), capture_output=True, text=True,
                           check=True, timeout=5, env=dict(os.environ, SCENARIO=scenario))
        self.assertEqual(p.stdout, result + '\n')
        self.assertEqual(p.stderr.strip(), actions)

    def test_input(self):
        for obj in (None, {}, dict(REQUEST, url='https://invalid'), dict(REQUEST, url='magnet:\nsecond'),
                    dict(REQUEST, directory='relative'), dict(REQUEST, directory='/' + chr(0))):
            self.check('', 'blocked_before_click:invalid_input', '', obj)

    def test_destination(self):
        for case, reason, trace in [('existing', 'existing_window', ''), ('wrong_menu', 'new_menu_unverified', ''),
                                    ('cloud', 'destination_unavailable', 'set new restore'),
                                    ('wrong_field', 'input_missing', 'set new restore'), ('duplicate_field', 'input_missing', 'set new restore'),
                                    ('prefilled', 'input_prefilled', 'set new restore')]:
            with self.subTest(case=case):
                self.check(case, 'blocked_before_click:' + reason, trace)

    def test_guard_blocks_before_any_action(self):
        for case, reason in [('no_session', 'session_unavailable'), ('off_console', 'not_on_console'),
                             ('login', 'login_incomplete'), ('locked', 'session_locked'), ('exit', 'client_exited'),
                             ('no_workspace', 'workspace_unavailable'), ('thunder', 'client_front_workspace'),
                             ('both', 'client_front_both'), ('active', 'client_active'),
                             ('ax_active', 'client_front_ax'), ('ax_split', 'client_front_ax'),
                             ('ax_keyboard', 'client_keyboard_focus'), ('no_ax', 'client_focus_unverified')]:
            with self.subTest(case=case):
                prefix = 'initial_' if reason.startswith('client_') else ''
                self.check(case, 'blocked_before_click:' + prefix + reason, '')

    def test_native_activation_after_menu_is_allowed(self):
        for case in ('after_menu', 'switch', 'ax_late'):
            self.check(case, 'button_dispatched:official_verification_required', 'set new restore bind press')

    def test_uncertain_after_binding_never_retries(self):
        for case, reason, trace in [('late_lock', 'session_locked', ''), ('changed', 'resource_unverified', ''),
                             ('write_error', 'resource_unverified', ''), ('wrong_url', 'resource_unverified', ''),
                             ('drift', 'destination_unverified', ''),
                             ('lost_reply', 'button_unverified', ' press'),
                             ('followup', 'followup_window', ' press')]:
            with self.subTest(case=case):
                self.check(case, 'awaiting_confirmation:' + reason, 'set new restore bind' + trace)

    def test_text_readback_is_not_button_readiness(self):
        self.check('unparsed', 'awaiting_confirmation:parse_not_ready', 'set new restore bind')
        for case in ('delayed',):
            self.check(case, 'button_dispatched:official_verification_required', 'set new restore bind press')

    def test_dispatch(self):
        result = 'button_dispatched:official_verification_required'
        self.check('current', result, 'new bind press')
        self.check('fresh', result, 'set new restore bind press')
        self.check('ax_stale', result, 'set new restore bind press')

    def test_preference_guards(self):
        for case, reason, trace in [
            ('recent', 'preference_unavailable', ''),
            ('write_pref_error', 'preference_unavailable', 'set restore'),
            ('failed_menu', 'new_menu_unverified', 'set new restore'),
            ('no_window', 'new_form_timeout', 'set new restore'),
            ('external', 'preference_restore_unverified', 'set new'),
            ('restore_error', 'preference_restore_unverified', 'set new restore'),
            ('mismatch', 'destination_unverified', 'set new restore')]:
            with self.subTest(case=case):
                self.check(case, 'blocked_before_click:' + reason, trace)
