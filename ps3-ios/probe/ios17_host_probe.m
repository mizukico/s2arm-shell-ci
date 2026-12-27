// PS3 iOS build probe: compile-only host/Metal API availability check.
// This file is never executed by the compile probe and contains no game code.
#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <Metal/Metal.h>
#import <QuartzCore/QuartzCore.h>
#include <os/proc.h>

@interface PS3ProbeMetalView : UIView
@end

@implementation PS3ProbeMetalView
+ (Class)layerClass {
    return [CAMetalLayer class];
}
@end

// Exercises the framework symbols the PS3 iOS host will depend on.
// Kept non-static so the compiler does not emit an unused-function warning.
int ps3_ios17_host_probe(void) {
    Class layerClass = [PS3ProbeMetalView layerClass];
    (void)layerClass;

    CADisplayLink *link = nil;
    (void)link;

    CAMetalLayer *layer = nil;
    (void)layer.pixelFormat;

    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    (void)device.name;

    MTLCompileOptions *options = [[MTLCompileOptions alloc] init];
    if (@available(iOS 14.0, *)) {
        options.preserveInvariance = YES;
    }
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
    options.fastMathEnabled = NO;
#pragma clang diagnostic pop

    UIWindow *window = nil;
    (void)window.rootViewController;

    size_t available = os_proc_available_memory();
    (void)available;
    return options.preserveInvariance ? 1 : 0;
}
