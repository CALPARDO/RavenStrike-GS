// Exercise the production delegate without launching Sparkle or touching the network.
#import "Updater.m"
#include <assert.h>

int main(void) {
    @autoreleasepool {
        gate = [RavenUpdates new];
        SPUStandardUpdaterController *host = [[SPUStandardUpdaterController alloc]
            initWithStartingUpdater:NO updaterDelegate:gate userDriverDelegate:nil];
        __block int attempts = 0;
        gate.install = ^{ attempts++; };
        assert(rs_link(1));
        rs_install();
        assert(attempts == 0);
        assert(![gate updaterShouldRelaunchApplication:host.updater]);
        assert(rs_link(0));
        rs_install();
        assert(attempts == 1);
        assert([gate updaterShouldRelaunchApplication:host.updater]);
        assert(!rs_link(1));
        [gate updater:host.updater didFinishUpdateCycleForUpdateCheck:SPUUpdateCheckUpdates error:nil];
        assert(rs_link(1));
        assert(!gate.install);
    }
    return 0;
}
