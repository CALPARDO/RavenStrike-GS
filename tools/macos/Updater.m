// Loaded only in the main Qt process. All calls run on the Cocoa main thread.
#import <Cocoa/Cocoa.h>
#import <Sparkle/Sparkle.h>

@interface RavenUpdates : NSObject <SPUUpdaterDelegate>
@property(nonatomic, copy) void (^install)(void);
@property(nonatomic, copy) NSString *version;
@property(nonatomic, copy) NSString *target;
@property(nonatomic) BOOL connected;
@property(nonatomic) BOOL installing;
@end

@implementation RavenUpdates
- (NSString *)feedURLStringForUpdater:(SPUUpdater *)updater {
    if (!self.target) return nil;
    return [NSString stringWithFormat:@"https://github.com/CALPARDO/RavenStrike-GS/releases/download/%@/appcast.xml", self.target];
}

- (NSSet<NSString *> *)allowedChannelsForUpdater:(SPUUpdater *)updater {
    return [self.target hasPrefix:@"dev-"] ? [NSSet setWithObject:@"development"] : [NSSet set];
}

- (BOOL)updater:(SPUUpdater *)updater shouldProceedWithUpdate:(SUAppcastItem *)item
    updateCheck:(SPUUpdateCheck)check error:(NSError **)error {
    if (!self.target) return YES;
    NSString *expected = [NSString stringWithFormat:@"https://github.com/CALPARDO/RavenStrike-GS/releases/download/%@/RavenStrike-GS-macos-arm64.zip", self.target];
    if ([item.fileURL.absoluteString isEqualToString:expected]) return YES;
    if (error) *error = [NSError errorWithDomain:@"RavenUpdates" code:1
        userInfo:@{NSLocalizedDescriptionKey: @"Signed build does not match selection."}];
    return NO;
}

- (BOOL)updater:(SPUUpdater *)updater willInstallUpdateOnQuit:(SUAppcastItem *)item
    immediateInstallationBlock:(void (^)(void))handler {
    self.version = item.displayVersionString;
    self.install = handler;
    return YES; // Stage until normal exit or an explicit operator request.
}

- (BOOL)updaterShouldRelaunchApplication:(SPUUpdater *)updater {
    // Also covers a manual Sparkle dialog left open while a link was opened.
    if (self.connected) return NO;
    self.installing = YES;
    return YES;
}

- (void)updater:(SPUUpdater *)updater didFinishUpdateCycleForUpdateCheck:(SPUUpdateCheck)check
    error:(NSError *)error {
    self.install = nil;
    self.version = nil;
    self.installing = NO;
}
@end

static RavenUpdates *gate;
static SPUStandardUpdaterController *controller;

int rs_start(void) {
    if (controller) return 1;
    gate = [RavenUpdates new];
    controller = [[SPUStandardUpdaterController alloc] initWithStartingUpdater:NO
        updaterDelegate:gate userDriverDelegate:nil];
    controller.updater.automaticallyChecksForUpdates = NO;
    controller.updater.automaticallyDownloadsUpdates = NO;
    NSError *error = nil;
    if (![controller.updater startUpdater:&error]) {
        NSLog(@"RavenStrike updater unavailable: %@", error);
        controller = nil;
        return 0;
    }
    return 1;
}

int rs_link(int active) {
    if (active && gate.installing) return 0;
    gate.connected = active != 0;
    return 1;
}
const char *rs_ready(void) { return gate.version.UTF8String; }
int rs_can_check(void) {
    return !gate.connected && !gate.installing && !gate.install && !controller.updater.sessionInProgress && controller.updater.canCheckForUpdates;
}
const char *rs_tag(void) { return [NSBundle.mainBundle.infoDictionary[@"RavenTag"] UTF8String]; }
int rs_number(void) { return [NSBundle.mainBundle.infoDictionary[@"RavenBuildNumber"] intValue]; }
void rs_check(const char *target) {
    if (!rs_can_check()) return;
    gate.target = target ? [NSString stringWithUTF8String:target] : nil;
    [controller checkForUpdates:nil];
}
void rs_install(void) {
    if (!gate.connected && !gate.installing && gate.install) gate.install();
}
