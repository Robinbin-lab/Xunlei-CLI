#import <Foundation/Foundation.h>
#import <AppKit/AppKit.h>
#import <CoreGraphics/CoreGraphics.h>
#include <sys/stat.h>
int main(int argc, const char **argv) { @autoreleasepool {
    NSMutableDictionary *out = [NSMutableDictionary dictionary];
    if (argc == 3 && strcmp(argv[1], "volume") == 0) {
        NSURL *url = [NSURL fileURLWithPath:@(argv[2])];
        NSError *error = nil;
        NSDictionary *r = [url resourceValuesForKeys:@[NSURLVolumeURLKey, NSURLVolumeUUIDStringKey, NSURLVolumeIsReadOnlyKey] error:&error];
        if (!r || !r[NSURLVolumeUUIDStringKey] || !r[NSURLVolumeURLKey]) { fprintf(stderr, "volume identity unavailable\n"); return 2; }
        struct stat s; if (stat(argv[2], &s)) return 2;
        out[@"mount_path"] = [r[NSURLVolumeURLKey] path];
        out[@"uuid"] = r[NSURLVolumeUUIDStringKey];
        out[@"read_only"] = r[NSURLVolumeIsReadOnlyKey] ?: @YES;
        out[@"device"] = @((unsigned long long)s.st_dev);
    } else if (argc == 2 && strcmp(argv[1], "session") == 0) {
        NSDictionary *s = CFBridgingRelease(CGSessionCopyCurrentDictionary());
        out[@"available"] = s ? @YES : @NO;
        out[@"on_console"] = s[(__bridge NSString *)kCGSessionOnConsoleKey] ?: @NO;
        out[@"login_done"] = s[(__bridge NSString *)kCGSessionLoginDoneKey] ?: @NO;
        out[@"locked"] = s[@"CGSSessionScreenIsLocked"] ?: @NO;
        out[@"lock_source"] = @"CGSessionCopyCurrentDictionary CGSSessionScreenIsLocked (absent means false on this OS; lock transition not yet accepted)";
        BOOL running = NO;
        for (NSRunningApplication *a in [[NSWorkspace sharedWorkspace] runningApplications])
            if ([a.bundleIdentifier isEqualToString:@"com.xunlei.Thunder"] && !a.terminated) running = YES;
        out[@"thunder_running"] = @(running);
    } else { return 2; }
    NSData *data = [NSJSONSerialization dataWithJSONObject:out options:0 error:nil];
    fwrite(data.bytes, 1, data.length, stdout); fputc('\n', stdout);
    return 0;
}}
