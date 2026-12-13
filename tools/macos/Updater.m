// Loaded only in the main Qt process. All calls run on the Cocoa main thread.
#import <Cocoa/Cocoa.h>
#import <Sparkle/Sparkle.h>

@interface RavenUpdates : NSObject <SPUUpdaterDelegate>
@property(nonatomic, copy) void (^install)(void);
@property(nonatomic, copy) NSString *version;
@property(nonatomic) BOOL connected;
@property(nonatomic) BOOL installing;
@end

@implementation RavenUpdates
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
    return !gate.connected && !gate.installing && !gate.install && controller.updater.canCheckForUpdates;
}
void rs_check(void) { if (rs_can_check()) [controller checkForUpdates:nil]; }
void rs_install(void) {
    if (!gate.connected && !gate.installing && gate.install) gate.install();
}
int rs_auto(void) { return controller.updater.automaticallyChecksForUpdates; }
void rs_set_auto(int enabled) {
    controller.updater.automaticallyChecksForUpdates = enabled != 0;
    controller.updater.automaticallyDownloadsUpdates = enabled != 0;
}
