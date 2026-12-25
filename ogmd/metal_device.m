#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdio.h>

int main(void) {
    @autoreleasepool {
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) {
            puts("unavailable");
            return 1;
        }
        printf("name=%s\n", device.name.UTF8String);
        printf("hasUnifiedMemory=%s\n", device.hasUnifiedMemory ? "yes" : "no");
        printf("recommendedMaxWorkingSetSize=%llu\n",
               (unsigned long long)device.recommendedMaxWorkingSetSize);
    }
    return 0;
}
