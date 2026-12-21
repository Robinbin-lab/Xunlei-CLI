// One request per process. Never launch, activate, dismiss, or retry an action.
#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>

static id app, form, panel;
static BOOL bound;
static BOOL newMenuAttempted;
static NSString *failure, *original;
static NSString *const taskTitle = @"新建下载任务";
static NSString *const panelTitle = @"选择下载目录";

static NSString *stop(NSString *reason) {
    if (!newMenuAttempted && [failure hasPrefix:@"client_"])
        return [@"blocked_before_click:initial_" stringByAppendingString:failure];
    return [(bound ? @"awaiting_confirmation:" : @"blocked_before_click:")
            stringByAppendingString:failure ?: reason];
}

static BOOL exact(id value, NSString *expected) {
    return [value isKindOfClass:NSString.class] && expected &&
           [value compare:expected options:NSLiteralSearch] == NSOrderedSame;
}

// Compare only against Thunder, never against the user's previous foreground app.
static NSString *guardReason(NSDictionary *session, pid_t target, pid_t current,
                             id frontmost, BOOL activated, pid_t focused, BOOL active) {
    if (!session) return @"session_unavailable";
    if (![session[(__bridge NSString *)kCGSessionOnConsoleKey] isEqual:@YES]) return @"not_on_console";
    if (![session[(__bridge NSString *)kCGSessionLoginDoneKey] isEqual:@YES]) return @"login_incomplete";
    id locked = session[@"CGSSessionScreenIsLocked"];
    if (locked && ![locked isEqual:@NO]) return @"session_locked";
    if (target <= 0) return @"client_exited";
    // Thunder can activate itself when opening its dialog. After our menu
    // action, ownership and form readback, not global focus, gate each step.
    if (newMenuAttempted) return nil;
    if (activated) return @"client_activated";
    if (current == target) return [frontmost isEqual:@YES] ? @"client_front_both" : @"client_front_workspace";
    if (current <= 0) return @"workspace_unavailable";
    if (focused == target) return @"client_keyboard_focus";
    if (active) return @"client_active";
    // Never trust an isolated AXFrontmost flag over two independent, matching
    // non-Thunder PIDs and an inactive owner. Unknown or split votes stop.
    if ([frontmost isEqual:@YES]) return focused == current ? nil : @"client_front_ax";
    if (![frontmost isEqual:@NO]) return @"client_focus_unverified";
    return nil;
}

// The offline harness supplies only these primitives, with dictionary fixtures.
#ifdef BACKGROUND_LINK_FIXTURE
static id attr(id node, NSString *key);
static BOOL safe(void);
static BOOL action(id node, NSString *name);
static BOOL writeValue(id node, NSString *value, BOOL resource);
static BOOL prepare(void);
static void pauseRead(void);
static id pref(NSString *key);
static BOOL setDirectory(NSString *path);
#else
static NSRunningApplication *owner;
static id systemAX;
static double deadline;
static BOOL clientActivated;

static id attr(id node, NSString *key) {
    if (!node) return nil;
    CFTypeRef result = NULL;
    AXError err = AXUIElementCopyAttributeValue((__bridge AXUIElementRef)node,
                                               (__bridge CFStringRef)key, &result);
    if (err == kAXErrorCannotComplete) failure = @"automation_timeout";
    return CFBridgingRelease(result);
}

static BOOL safe(void) {
    if (failure) return NO;
    // Drain workspace notifications too, to catch a switch away and back.
    CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.001, false);
    NSDictionary *session = CFBridgingRelease(CGSessionCopyCurrentDictionary());
    id frontmost = newMenuAttempted ? nil : attr(app, @"AXFrontmost");
    pid_t focused = 0;
    if ([frontmost isEqual:@YES]) {
        id currentApp = attr(systemAX, @"AXFocusedApplication");
        if (!currentApp || AXUIElementGetPid((__bridge AXUIElementRef)currentApp, &focused) != kAXErrorSuccess)
            focused = 0;
    }
    if (!failure) failure = guardReason(session, owner.terminated ? 0 : owner.processIdentifier,
        NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier, frontmost, clientActivated, focused, owner.active);
    if (!failure && NSProcessInfo.processInfo.systemUptime >= deadline) failure = @"automation_timeout";
    return !failure;
}

static BOOL prepare(void) {
    if (!AXIsProcessTrusted()) { failure = @"permission_denied"; return NO; }
    NSArray *apps = [NSRunningApplication runningApplicationsWithBundleIdentifier:@"com.xunlei.Thunder"];
    if (apps.count != 1) return NO;
    owner = apps.firstObject;
    if (owner.processIdentifier <= 0 || !owner.finishedLaunching) return NO;
    NSWorkspace *ws = NSWorkspace.sharedWorkspace;
    [ws.notificationCenter addObserverForName:NSWorkspaceDidActivateApplicationNotification
        object:nil queue:nil usingBlock:^(NSNotification *note) {
            NSRunningApplication *active = note.userInfo[NSWorkspaceApplicationKey];
            if (active.processIdentifier == owner.processIdentifier) clientActivated = YES;
        }];
    app = CFBridgingRelease(AXUIElementCreateApplication(owner.processIdentifier));
    systemAX = CFBridgingRelease(AXUIElementCreateSystemWide());
    if (!app || !systemAX || AXUIElementSetMessagingTimeout((__bridge AXUIElementRef)systemAX, 1) != kAXErrorSuccess)
        return NO;
    deadline = NSProcessInfo.processInfo.systemUptime + 12;
    return safe();
}

static BOOL owned(id node) {
    pid_t pid = 0;
    return node && AXUIElementGetPid((__bridge AXUIElementRef)node, &pid) == kAXErrorSuccess &&
           pid == owner.processIdentifier;
}

static CFStringRef const domain = CFSTR("com.xunlei.Thunder");
static id pref(NSString *key) {
    if (!CFPreferencesSynchronize(domain, kCFPreferencesCurrentUser, kCFPreferencesAnyHost)) return nil;
    return CFBridgingRelease(CFPreferencesCopyValue((__bridge CFStringRef)key, domain,
                                                   kCFPreferencesCurrentUser, kCFPreferencesAnyHost));
}
static BOOL setDirectory(NSString *path) {
    CFPreferencesSetValue(CFSTR("specifySavePath"), (__bridge CFStringRef)path, domain,
                          kCFPreferencesCurrentUser, kCFPreferencesAnyHost);
    return CFPreferencesSynchronize(domain, kCFPreferencesCurrentUser, kCFPreferencesAnyHost);
}

static BOOL action(id node, NSString *name) {
    if (!owned(node) || ![attr(node, @"AXEnabled") isEqual:@YES] || !safe()) return NO;
    // The first native action in drive() is always the verified New menu item.
    newMenuAttempted = YES;
    AXError result = AXUIElementPerformAction((__bridge AXUIElementRef)node, (__bridge CFStringRef)name);
    BOOL unchanged = safe();
    // A lost new-menu reply permits observation only. Never repeat a press.
    return unchanged && (result == kAXErrorSuccess || (!bound && result == kAXErrorCannotComplete));
}

static BOOL writeValue(id node, NSString *value, BOOL resource) {
    Boolean settable = false;
    if (!owned(node)) { failure = @"input_owner_unverified"; return NO; }
    id enabled = attr(node, @"AXEnabled");
    if (failure) return NO;
    if ((enabled || !resource) && ![enabled isEqual:@YES]) { failure = @"input_disabled"; return NO; }
    if (AXUIElementIsAttributeSettable((__bridge AXUIElementRef)node, kAXValueAttribute, &settable) != kAXErrorSuccess ||
        !settable) { failure = @"input_not_writable"; return NO; }
    if (!safe()) return NO;
    // Even a failed IPC response can mean that the link is now in the form.
    if (resource) bound = YES;
    AXError result = AXUIElementSetAttributeValue((__bridge AXUIElementRef)node, kAXValueAttribute,
                                                 (__bridge CFStringRef)value);
    BOOL unchanged = safe();
    return unchanged && result == kAXErrorSuccess;
}

static void pauseRead(void) { [NSThread sleepForTimeInterval:0.1]; }
#endif

static NSArray *children(id node) {
    id items = attr(node, @"AXChildren");
    return [items isKindOfClass:NSArray.class] ? items : nil;
}

static NSArray *matching(NSArray *nodes, NSString *role, NSString *title, NSString *identifier) {
    NSMutableArray *matches = [NSMutableArray array];
    for (id node in nodes) {
        if (exact(attr(node, @"AXRole"), role) && (!title || exact(attr(node, @"AXTitle"), title)) &&
            (!identifier || exact(attr(node, @"AXIdentifier"), identifier))) [matches addObject:node];
    }
    return matches;
}

static id only(NSArray *nodes) { return nodes.count == 1 ? nodes.firstObject : nil; }

static id menuItem(NSArray *titles, NSString *identifier) {
    NSMutableArray *found = [NSMutableArray array];
    for (id top in children(attr(app, @"AXMenuBar"))) {
        for (id menu in matching(children(top), @"AXMenu", nil, nil)) {
            for (id item in matching(children(menu), @"AXMenuItem", nil, identifier))
                if ([titles containsObject:attr(item, @"AXTitle")]) [found addObject:item];
        }
    }
    return only(found);
}

// Only the new form, its own chooser and the explicitly requested sheet may coexist.
static BOOL windows(BOOL wantForm, BOOL wantPanel, BOOL wantSheet) {
    if (!safe()) return NO;
    NSArray *all = attr(app, @"AXWindows");
    if (![all isKindOfClass:NSArray.class]) return NO;
    id f = nil, p = nil;
    for (id w in all) {
        NSString *title = attr(w, @"AXTitle"), *sub = attr(w, @"AXSubrole");
        NSArray *items = children(w);
        if (!sub || !items) return NO;
        NSArray *sheets = matching(items, @"AXSheet", nil, nil);
        if (exact(title, panelTitle)) {
            if (p || !wantPanel || !exact(sub, @"AXDialog") || !exact(attr(w, @"AXIdentifier"), @"open-panel") ||
                sheets.count != (NSUInteger)wantSheet || (wantSheet && !exact(attr(only(sheets), @"AXIdentifier"), @"GoToWindow"))) return NO;
            p = w;
        } else if (sheets.count) return NO;
        else if (exact(title, taskTitle)) {
            if (f || !wantForm) return NO;
            f = w;
        } else if (exact(title, @"下载任务已存在") || !exact(sub, @"AXStandardWindow") ||
                   [attr(w, @"AXModal") isEqual:@YES]) return NO;
    }
    if (wantForm && (!f || (form && ![form isEqual:f]))) return NO;
    if (wantPanel && (!p || (panel && ![panel isEqual:p]))) return NO;
    if (wantForm && ![all.firstObject isEqual:p ?: f]) return NO;
    if (f) form = f;
    if (p) panel = p;
    return !failure;
}

static BOOL waitWindow(BOOL chooser, BOOL sheet) {
    for (int i = 0; i < 12 && !failure; i++) {
        if (windows(YES, chooser, sheet)) return YES;
        pauseRead();
    }
    return NO;
}

static NSString *destination(id *chooser) {
    NSArray *items = children(form);
    id popup = only(matching(items, @"AXPopUpButton", nil, @"_NS:40"));
    id button = only(matching(items, @"AXButton", @"选择本地目录", nil));
    NSArray *checks = matching(items, @"AXCheckBox", nil, nil);
    if (checks.count != 2 || ![attr(only(matching(checks, @"AXCheckBox", nil, @"_NS:15")), @"AXValue") isEqual:@1] ||
        ![attr(only(matching(checks, @"AXCheckBox", nil, @"_NS:79")), @"AXValue") isEqual:@0] ||
        ![attr(popup, @"AXEnabled") isEqual:@YES] || ![attr(button, @"AXEnabled") isEqual:@YES]) return nil;
    for (id other in matching(items, @"AXPopUpButton", nil, nil))
        if (![other isEqual:popup] && ![attr(other, @"AXEnabled") isEqual:@NO]) return nil;
    NSString *path = attr(popup, @"AXHelp");
    if (![path isKindOfClass:NSString.class] || ![path hasPrefix:@"/"]) return nil;
    if (chooser) *chooser = button;
    return path;
}

// Caller holds the shared delivery lock. Touch only the fixed-directory key,
// never the mode or LastSavePath. Restore before binding any resource.
static NSString *openAt(id create, NSString *path) {
    NSString *key = @"specifySavePath";
    id old = pref(key);
    if (!exact(old, original) || ![pref(@"savePathOption") isEqual:@1] || ![old isKindOfClass:NSString.class] || ![old hasPrefix:@"/"])
        return @"preference_unavailable";
    BOOL change = !exact(old, path), restored = NO;
    NSString *reason = nil;
    @try {
        if ((change && !setDirectory(path)) || !exact(pref(key), path)) reason = @"preference_unavailable";
        else if (!windows(NO, NO, NO) || !action(create, @"AXPress")) reason = @"new_menu_unverified";
        else if (!waitWindow(NO, NO)) reason = @"new_form_timeout";
    } @finally {
        id now = pref(key);
        if (change && exact(now, path)) setDirectory(old);
        restored = exact(pref(key), old) && [pref(@"savePathOption") isEqual:@1];
        if (!restored) failure = @"preference_restore_unverified";
    }
    return restored ? reason : failure;
}

static id linkField(void) {
    id group = only(matching(children(form), @"AXGroup", nil, @"_NS:246"));
    id scroll = only(matching(children(group), @"AXScrollArea", nil, @"_NS:250"));
    return only(matching(children(scroll), @"AXTextArea", nil, @"_NS:254"));
}

static NSString *drive(NSString *url, NSString *path) {
    if (!prepare()) return stop(@"process_unverified");
    if (!windows(NO, NO, NO)) return stop(@"existing_window");
    id create = menuItem(@[taskTitle], @"_NS:69");
    if (!create || !windows(NO, NO, NO)) return stop(@"new_menu_unverified");
    NSString *problem = openAt(create, path);
    if (problem) return stop(problem);
    NSString *actual = destination(NULL);
    if (!actual) return stop(@"destination_unavailable");
    if (!exact(actual, path)) return stop(@"destination_unverified");
    id field = nil;
    for (int i = 0; i < 10; i++) {
        if (!windows(YES, NO, NO)) return stop(@"window_unverified");
        field = linkField();
        if (field && attr(field, @"AXValue")) break;
        pauseRead();
    }
    if (!field) return stop(@"input_missing");
    if (!windows(YES, NO, NO) || ![field isEqual:linkField()]) return stop(@"window_unverified");
    id initial = attr(field, @"AXValue");
    if (![initial isKindOfClass:NSString.class]) return stop(@"input_unverified");
    if (!exact(initial, @"")) return stop(@"input_prefilled");
    if (!exact(destination(NULL), path)) return stop(@"destination_unverified");
    if (!writeValue(field, url, YES)) return stop(bound ? @"resource_unverified" : @"input_unverified");
    if (!windows(YES, NO, NO) || ![field isEqual:linkField()] ||
        !exact(attr(field, @"AXValue"), url)) return stop(@"resource_unverified");
    // Reading AXValue back does not prove textDidChange: processed the URL.
    // Observe downloadBtn before the final path check. Do not retype.
    for (int i = 0; ; i++) {
        if (!windows(YES, NO, NO)) return stop(@"window_changed");
        if (![field isEqual:linkField()] || !exact(attr(field, @"AXValue"), url)) return stop(@"resource_unverified");
        id ready = only(matching(children(form), @"AXButton", @"立即下载", nil));
        if (!ready) return stop(@"button_unverified");
        if ([attr(ready, @"AXEnabled") isEqual:@YES]) break;
        if (i >= 19) return stop(@"parse_not_ready");
        pauseRead();
    }
    if (!windows(YES, NO, NO) || !exact(destination(NULL), path)) return stop(@"destination_unverified");
    for (int i = 0; i < 12; i++) {
        if (!windows(YES, NO, NO)) return stop(@"window_changed");
        id button = only(matching(children(form), @"AXButton", @"立即下载", nil));
        if (![field isEqual:linkField()] || !exact(attr(field, @"AXValue"), url))
            return stop(@"resource_unverified");
        if (!exact(destination(NULL), path)) return stop(@"destination_unverified");
        if ([attr(button, @"AXEnabled") isEqual:@YES]) {
            if (!windows(YES, NO, NO) || ![button isEqual:only(matching(children(form), @"AXButton", @"立即下载", nil))] ||
                ![field isEqual:linkField()] || !exact(attr(field, @"AXValue"), url) ||
                !exact(destination(NULL), path)) return stop(@"window_changed");
            if (!action(button, @"AXPress")) return stop(@"button_unverified");
            for (int j = 0; j < 12; j++) { pauseRead(); if (!safe()) return stop(@"foreground_lost"); }
            if (!windows(NO, NO, NO)) return stop(@"followup_window");
            return @"button_dispatched:official_verification_required";
        }
        pauseRead();
    }
    return stop(@"button_unverified");
}

static NSString *request(NSData *data) {
    if (!data.length || data.length > 1048576) return stop(@"invalid_input");
    id obj = [NSJSONSerialization JSONObjectWithData:data options:0 error:NULL];
    if (![obj isKindOfClass:NSDictionary.class] || [obj count] != 3) return stop(@"invalid_input");
    original = obj[@"original"];
    if (![original isKindOfClass:NSString.class]) return stop(@"invalid_input");
    NSString *url = obj[@"url"], *path = obj[@"directory"];
    for (id value in @[url ?: NSNull.null, path ?: NSNull.null]) {
        if (![value isKindOfClass:NSString.class] || [value rangeOfCharacterFromSet:NSCharacterSet.controlCharacterSet].location != NSNotFound ||
            [value rangeOfCharacterFromSet:NSCharacterSet.newlineCharacterSet].location != NSNotFound) return stop(@"invalid_input");
    }
    if (![path hasPrefix:@"/"] || !([url.lowercaseString hasPrefix:@"magnet:"] || [url.lowercaseString hasPrefix:@"ed2k://"]))
        return stop(@"invalid_input");
    return drive(url, path);
}

int main(void) {
    @autoreleasepool {
        if (NSProcessInfo.processInfo.arguments.count == 2 && [NSProcessInfo.processInfo.arguments.lastObject isEqual:@"read"]) {
            id path = pref(@"specifySavePath");
            if (![path isKindOfClass:NSString.class] || ![path hasPrefix:@"/"] || ![pref(@"savePathOption") isEqual:@1]) return 2;
            NSData *data = [NSJSONSerialization dataWithJSONObject:@{ @"path":path } options:0 error:NULL];
            if (!data) return 2;
            [NSFileHandle.fileHandleWithStandardOutput writeData:data];
            return 0;
        }
        @try { puts(request(NSFileHandle.fileHandleWithStandardInput.readDataToEndOfFile).UTF8String); }
        @catch (NSException *error) { puts(stop(@"window_unverified").UTF8String); }
    }
    return 0;
}
