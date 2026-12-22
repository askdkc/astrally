// Convert Vision's face-relative, bottom-left coordinates to image fractions.
#import <Foundation/Foundation.h>
#import <Vision/Vision.h>

// Optional foreground matte. Preserve a usable face detection on older systems.
static NSArray *matte(VNImageRequestHandler *handler, const char *path) {
    if (@available(macOS 12.0, *)) {
        VNGeneratePersonSegmentationRequest *request = [VNGeneratePersonSegmentationRequest new];
        request.qualityLevel = VNGeneratePersonSegmentationRequestQualityLevelAccurate;
        request.outputPixelFormat = kCVPixelFormatType_OneComponent8;
        if (![handler performRequests:@[request] error:nil] || !request.results.count) return nil;
        CVPixelBufferRef buffer = request.results.firstObject.pixelBuffer;
        size_t w = CVPixelBufferGetWidth(buffer), h = CVPixelBufferGetHeight(buffer);
        if (CVPixelBufferLockBaseAddress(buffer, kCVPixelBufferLock_ReadOnly)) return nil;
        NSMutableData *data = [NSMutableData dataWithCapacity:w*h];
        const uint8_t *row = CVPixelBufferGetBaseAddress(buffer);
        for (size_t y = 0; y < h; ++y) {
            [data appendBytes:row length:w];
            row += CVPixelBufferGetBytesPerRow(buffer);
        }
        CVPixelBufferUnlockBaseAddress(buffer, kCVPixelBufferLock_ReadOnly);
        if ([data writeToFile:@(path) atomically:YES]) return @[@(w), @(h)];
    }
    return nil;
}

static NSArray *region(VNFaceLandmarkRegion2D *points, CGRect box) {
    CGFloat x0 = 1, x1 = 0, y0 = 1, y1 = 0;
    for (NSUInteger i = 0; i < points.pointCount; ++i) {
        CGPoint p = points.normalizedPoints[i];
        CGFloat x = box.origin.x + box.size.width * p.x;
        CGFloat y = 1 - box.origin.y - box.size.height * p.y;
        x0 = MIN(x0, x); x1 = MAX(x1, x);
        y0 = MIN(y0, y); y1 = MAX(y1, y);
    }
    return @[@((x0+x1)/2), @((y0+y1)/2), @(x1-x0), @(y1-y0)];
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 2 && argc != 3) return 1;
        BOOL benchmark = argc == 3 && !strcmp(argv[1], "--benchmark");
        NSURL *url = [NSURL fileURLWithPath:@(argv[benchmark ? 2 : 1])];
        VNImageRequestHandler *handler = [[VNImageRequestHandler alloc] initWithURL:url options:@{}];
        VNDetectFaceLandmarksRequest *request = [VNDetectFaceLandmarksRequest new];
        NSError *error = nil;
        if (![handler performRequests:@[request] error:&error]) {
            fprintf(stderr, "%s\n", error.localizedDescription.UTF8String);
            return 1;
        }
        if (request.results.count != 1) {
            fprintf(stderr, "Expected one face, found %lu\n", (unsigned long)request.results.count);
            return 1;
        }
        VNFaceObservation *face = request.results.firstObject;
        VNFaceLandmarks2D *marks = face.landmarks;
        CGRect b = face.boundingBox;
        NSArray *a = region(marks.leftEye, b), *c = region(marks.rightEye, b);
        NSArray *lip = region(marks.outerLips, b);
        NSArray *seam = marks.innerLips.pointCount ? region(marks.innerLips, b) : lip;
        BOOL ordered = [a[0] doubleValue] < [c[0] doubleValue];
        NSMutableDictionary *result = [@{@"image_left": ordered ? a : c,
                                        @"image_right": ordered ? c : a,
                                        @"mouth": @[lip[0], seam[1], lip[2]]} mutableCopy];
        if (benchmark) {
            if (!marks.leftEye.pointCount || !marks.rightEye.pointCount ||
                !marks.outerLips.pointCount || !marks.faceContour.pointCount ||
                !marks.nose.pointCount) {
                fprintf(stderr, "Incomplete facial landmarks\n");
                return 1;
            }
            result[@"contour"] = region(marks.faceContour, b);
            result[@"nose"] = region(marks.nose, b);
            result[@"lips"] = lip;
            result[@"revision"] = @(request.revision);
            if (face.yaw) result[@"yaw_radians"] = face.yaw;
        } else if (argc == 3) {
            result[@"matte"] = matte(handler, argv[2]);
        }
        NSData *data = [NSJSONSerialization dataWithJSONObject:result options:0 error:nil];
        [[NSFileHandle fileHandleWithStandardOutput] writeData:data];
    }
    return 0;
}
