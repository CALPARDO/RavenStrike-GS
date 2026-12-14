// Compiled solely inside throwaway copies of the packaged GS, after artifact upload.
#import "Updater.m"
#include <assert.h>

static void probe(void) {
    NSDictionary *info = NSBundle.mainBundle.infoDictionary;
    NSString *version = info[@"CFBundleVersion"];
    NSString *mode = info[@"ProbeMode"];
    NSString *dir = info[@"ProbeDirectory"];
    void (^record)(NSString *) = ^(NSString *event) {
        NSString *path = [dir stringByAppendingPathComponent:event];
        [version writeToFile:path atomically:YES encoding:NSUTF8StringEncoding error:nil];
    };
    if (!controller) { record(@"missing"); exit(2); }
    if ([version isEqualToString:@"1.0.1"]) {
        record(@"launched");
        [NSApp terminate:nil];
        return;
    }
    if (![NSFileManager.defaultManager fileExistsAtPath:[dir stringByAppendingPathComponent:@"started"]]) {
        assert(!controller.updater.automaticallyChecksForUpdates);
        assert(!controller.updater.automaticallyDownloadsUpdates);
        record(@"started");
        controller.updater.automaticallyDownloadsUpdates = YES;
        assert(controller.updater.automaticallyDownloadsUpdates);
        [controller.updater checkForUpdatesInBackground];
    }
    if (rs_ready()) {
        record(@"staged");
        if ([mode isEqualToString:@"quit"]) [NSApp terminate:nil];
        else rs_install();
        return;
    }
    if ([mode hasPrefix:@"bad"] && [NSFileManager.defaultManager fileExistsAtPath:
            [dir stringByAppendingPathComponent:@"response"]] && !controller.updater.sessionInProgress) {
        record(@"rejected");
        [NSApp terminate:nil];
        return;
    }
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, NSEC_PER_SEC), dispatch_get_main_queue(), ^{probe();});
}

__attribute__((constructor)) static void scheduleProbe(void) {
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, 3 * NSEC_PER_SEC), dispatch_get_main_queue(), ^{probe();});
}
