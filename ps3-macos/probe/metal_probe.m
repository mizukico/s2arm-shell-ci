// PS3 macOS bring-up probe: Metal device check plus a headless offscreen
// render-and-readback. No window, no game data.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdint.h>
#include <stdio.h>

int main(void) {
    @autoreleasepool {
        NSArray<id<MTLDevice>> *all = MTLCopyAllDevices();
        printf("[metal-probe] all_devices=%lu\n", (unsigned long)all.count);
        for (id<MTLDevice> d in all) {
            printf("[metal-probe] device=%s low_power=%d headless=%d removable=%d unified=%d max_buffer=%lu\n",
                   [[d name] UTF8String], (int)[d isLowPower], (int)[d isHeadless],
                   (int)[d isRemovable], (int)[d hasUnifiedMemory],
                   (unsigned long)[d maxBufferLength]);
        }

        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (dev == nil) {
            printf("[metal-probe] default_device=NONE\n");
            return 2;
        }
        printf("[metal-probe] default_device=%s unified=%d recommended_working_set=%llu\n",
               [[dev name] UTF8String], (int)[dev hasUnifiedMemory],
               (unsigned long long)[dev recommendedMaxWorkingSetSize]);

        id<MTLCommandQueue> queue = [dev newCommandQueue];
        if (queue == nil) {
            printf("[metal-probe] queue=NONE\n");
            return 3;
        }

        MTLTextureDescriptor *td =
            [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
                                                               width:64
                                                              height:64
                                                           mipmapped:NO];
        td.usage = MTLTextureUsageRenderTarget;
        td.storageMode = MTLStorageModePrivate;

        id<MTLTexture> tex = [dev newTextureWithDescriptor:td];
        if (tex == nil) {
            printf("[metal-probe] texture=NONE\n");
            return 4;
        }

        MTLRenderPassDescriptor *rp = [MTLRenderPassDescriptor renderPassDescriptor];
        rp.colorAttachments[0].texture = tex;
        rp.colorAttachments[0].loadAction = MTLLoadActionClear;
        rp.colorAttachments[0].storeAction = MTLStoreActionStore;
        rp.colorAttachments[0].clearColor =
            MTLClearColorMake(64.0 / 255.0, 128.0 / 255.0, 192.0 / 255.0, 1.0);

        id<MTLBuffer> out = [dev newBufferWithLength:256 options:MTLResourceStorageModeShared];
        if (out == nil) {
            printf("[metal-probe] readback_buffer=NONE\n");
            return 5;
        }

        id<MTLCommandBuffer> cb = [queue commandBuffer];
        id<MTLRenderCommandEncoder> enc = [cb renderCommandEncoderWithDescriptor:rp];
        [enc endEncoding];
        id<MTLBlitCommandEncoder> blit = [cb blitCommandEncoder];
        [blit copyFromTexture:tex
                  sourceSlice:0
                  sourceLevel:0
                 sourceOrigin:MTLOriginMake(0, 0, 0)
                   sourceSize:MTLSizeMake(1, 1, 1)
                     toBuffer:out
            destinationOffset:0
       destinationBytesPerRow:4
     destinationBytesPerImage:4];
        [blit endEncoding];
        [cb commit];
        [cb waitUntilCompleted];

        printf("[metal-probe] command_buffer status=%ld error=%s\n", (long)[cb status],
               [cb error] != nil ? [[[cb error] localizedDescription] UTF8String] : "none");
        if ([cb status] != MTLCommandBufferStatusCompleted) {
            return 6;
        }

        const uint8_t *px = (const uint8_t *)[out contents];
        printf("[metal-probe] offscreen_readback bytes=%02X %02X %02X %02X (expect C0 80 40 FF in BGRA8)\n",
               px[0], px[1], px[2], px[3]);
        if (px[0] != 0xC0 || px[1] != 0x80 || px[2] != 0x40 || px[3] != 0xFF) {
            printf("[metal-probe] offscreen_readback=MISMATCH\n");
            return 7;
        }
        printf("[metal-probe] offscreen_readback=OK\n");
        return 0;
    }
}
