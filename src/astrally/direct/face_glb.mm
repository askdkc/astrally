// Direct, static GLB replay on Apple silicon. No scene conversion, plugin or display.
#import <Foundation/Foundation.h>
#import <CommonCrypto/CommonDigest.h>
#import <Metal/Metal.h>
#import <mach-o/dyld.h>
#import <mach-o/getsect.h>
#import <mach-o/ldsyms.h>
#import <simd/simd.h>
#include <png.h>
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <future>
#include <map>
#include <set>
#include <span>
#include <stdexcept>
#include <string>
#include <vector>

namespace fs = std::filesystem;
using namespace std;
using Clock = chrono::steady_clock;
using Bytes = span<const uint8_t>;
using Dict = NSDictionary *;
using Array = NSArray *;
using V3 = simd_double3;
using Pipeline = id<MTLComputePipelineState>;
using Buffer = id<MTLBuffer>;
using Texture = id<MTLTexture>;
constexpr int views = 8, parts = 15;
static NSArray *directions, *roles;
static NSString *engineHash;
static NSString *const faceBorder = @"geometry-face-border/1";

double elapsed(Clock::time_point start) {
    return chrono::duration<double>(Clock::now() - start).count();
}
void require(bool valid, const char *message) {
    if (!valid)
        throw runtime_error(message);
}
void require(bool valid, const string &message) {
    if (!valid)
        throw runtime_error(message);
}
string text(NSString *value) {
    require([value isKindOfClass:NSString.class] && value.length, "Expected text");
    string s(value.UTF8String);
    require(s.size() == [value lengthOfBytesUsingEncoding:NSUTF8StringEncoding], "Embedded NUL");
    return s;
}
NSString *ns(const string &s) { return [NSString stringWithUTF8String:s.c_str()]; }
double number(id v) {
    require([v isKindOfClass:NSNumber.class] && isfinite([v doubleValue]), "Expected finite number");
    return [v doubleValue];
}
size_t integer(id v, size_t cap = UINT32_MAX) {
    double d = number(v);
    require(d >= 0 && d <= cap && trunc(d) == d, "Invalid integer or index");
    return size_t(d);
}
Array listOf(id v) {
    require([v isKindOfClass:NSArray.class], "Expected array");
    return v;
}
Dict dict(id v) {
    require([v isKindOfClass:NSDictionary.class], "Expected object");
    return v;
}
id item(Array list, id index) {
    size_t i = integer(index);
    require(i < listOf(list).count, "Index outside table");
    return list[i];
}
NSString *hashBytes(Bytes b) {
    require(b.size() <= UINT32_MAX, "Oversized input");
    uint8_t sum[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(b.data(), CC_LONG(b.size()), sum);
    char hex[65];
    for (int i = 0; i < 32; i++)
        snprintf(hex + 2 * i, 3, "%02x", sum[i]);
    return [NSString stringWithUTF8String:hex];
}
Bytes bytes(NSData *data) { return {static_cast<const uint8_t *>(data.bytes), data.length}; }
NSData *readFile(const fs::path &path, bool mapped = false) {
    require(fs::is_regular_file(path) && !fs::is_symlink(path) &&
                fs::canonical(path) == fs::absolute(path).lexically_normal() &&
                fs::file_size(path) <= 512 * 1024 * 1024,
            "Invalid local file: " + path.string());
    NSData *d = [NSData dataWithContentsOfFile:ns(path.string())
                                       options:(mapped ? NSDataReadingMappedIfSafe : 0)error:nullptr];
    require(d != nil, "Failed to read " + path.string());
    return d;
}
NSData *pinned(const fs::path &root, Dict pin) {
    fs::path p = text(pin[@"file"]);
    require(!p.is_absolute() && p.lexically_normal() == p && *p.begin() != "..", "Invalid relative pin");
    NSData *data = readFile(root / p);
    require([hashBytes(bytes(data)) isEqual:pin[@"sha256"]], "Stale asset: " + p.string());
    return data;
}
Dict parse(NSData *d) {
    NSError *error = nil;
    id obj = [NSJSONSerialization JSONObjectWithData:d options:0 error:&error];
    require(obj != nil, "Malformed JSON");
    return dict(obj);
}
NSData *serialize(Dict d) {
    NSError *error = nil;
    NSData *result = [NSJSONSerialization dataWithJSONObject:d
                                                     options:NSJSONWritingSortedKeys
                                                       error:&error];
    require(result != nil, "Could not encode report");
    return result;
}
uint32_t word(Bytes src, size_t off) {
    uint32_t n;
    require(off + 4 <= src.size(), "Truncated GLB");
    memcpy(&n, src.data() + off, 4);
    return n;
}
struct Image {
    uint32_t w, h;
    vector<uint8_t> data;
};
Image decode(Bytes b, bool mask = false, bool rgbOnly = false) {
    require(b.size() > 33 && b[24] == (mask ? 16 : 8) &&
                (mask ? b[25] == 0 : (b[25] == 2 || (!rgbOnly && b[25] == 6))),
            "Wrong PNG channel format");
    for (size_t pos = 8; pos + 12 <= b.size();) {
        size_t length = __builtin_bswap32(word(b, pos));
        require(length <= b.size() - pos - 12, "Truncated PNG chunk");
        // Embedded glTF textures follow the stored UVs. Blender writes EXIF
        // there even when no orientation tag is present.
        require(memcmp(b.data() + pos + 4, "acTL", 4) &&
                    (rgbOnly || memcmp(b.data() + pos + 4, "eXIf", 4)),
                "Expected one upright PNG");
        if (!memcmp(b.data() + pos + 4, "IDAT", 4))
            break;
        pos += length + 12;
    }
    png_image im{};
    im.version = PNG_IMAGE_VERSION;
    require(png_image_begin_read_from_memory(&im, b.data(), b.size()), "PNG header");
    struct Free {
        png_image *p;
        ~Free() { png_image_free(p); }
    } freeImage{&im};
    require(im.width && im.height && uint64_t(im.width) * im.height <= 12000000, "Bad PNG size");
    im.format = mask ? PNG_FORMAT_LINEAR_Y : PNG_FORMAT_RGBA;
    Image img{im.width, im.height, vector<uint8_t>(PNG_IMAGE_SIZE(im))};
    require(png_image_finish_read(&im, nullptr, img.data.data(), 0, nullptr), "Corrupt PNG");
    return img;
}

struct GLB {
    Dict doc;
    Bytes bin;
    explicit GLB(Bytes raw) {
        require(word(raw, 0) == 0x46546c67 && word(raw, 4) == 2 && word(raw, 8) == raw.size() &&
                    word(raw, 16) == 0x4e4f534a,
                "Expected GLB 2");
        size_t length = word(raw, 12), end = 20 + length;
        require(!(length % 4) && end + 8 <= raw.size() && word(raw, end + 4) == 0x004e4942 &&
                    end + 8 + word(raw, end) == raw.size(),
                "Invalid GLB chunks");
        doc = parse([NSData dataWithBytes:raw.data() + 20 length:length]);
        bin = raw.subspan(end + 8);
        Array buffers = listOf(doc[@"buffers"]);
        require([doc[@"asset"][@"version"] isEqual:@"2.0"] && buffers.count == 1 &&
                    !buffers[0][@"uri"] && !doc[@"skins"] && !doc[@"animations"] &&
                    !doc[@"extensionsRequired"] && !doc[@"extensions"],
                "Expected static embedded GLB");
        for (NSString *ext in doc[@"extensionsUsed"])
            require([ext isEqual:@"KHR_materials_specular"], "Unsupported GLB extension");
        size_t used = integer(buffers[0][@"byteLength"], bin.size());
        require(bin.size() - used < 4, "Unexpected binary payload");
        bin = bin.first(used);
    }
    Bytes view(id index) const {
        Dict v = item(doc[@"bufferViews"], index);
        size_t off = integer(v[@"byteOffset"] ?: @0, bin.size()),
               len = integer(v[@"byteLength"], bin.size() - off);
        require(integer(v[@"buffer"]) == 0 && !v[@"byteStride"] && !v[@"extensions"] && len,
                "Expected contiguous embedded buffer view");
        return bin.subspan(off, len);
    }
    template <typename T> span<const T> accessor(id i, int component, NSString *kind) const {
        Dict a = item(doc[@"accessors"], i);
        require([kind isEqual:a[@"type"]] && integer(a[@"componentType"]) == size_t(component) &&
                    !a[@"normalized"] && !a[@"sparse"] && !a[@"extensions"],
                "Unsupported accessor");
        Bytes src = view(a[@"bufferView"]);
        size_t off = integer(a[@"byteOffset"] ?: @0, src.size()),
               n = integer(a[@"count"], (src.size() - off) / sizeof(T));
        require(n && (uintptr_t(src.data() + off) % alignof(T) == 0), "Empty or misaligned accessor");
        return {reinterpret_cast<const T *>(src.data() + off), n};
    }
};

struct Pos {
    float x, y, z;
};
struct UV {
    float u, v;
};
struct alignas(8) Vertex {
    Pos pos, normal;
    UV uv;
    uint32_t object;
};
struct Material {
    simd_float4 color;
    float roughness, specular;
    int texture;
    uint32_t mask;
};
struct Camera {
    simd_float4 right, up, toward, center, frame;
};
struct Params {
    uint32_t w, h, lines, span[17];
};
static_assert(sizeof(Vertex) == 40 && sizeof(Material) == 32 && sizeof(Camera) == 80);
V3 vec(Pos a) { return {a.x, a.y, a.z}; }
Pos world(Pos a) {
    require(isfinite(a.x) && isfinite(a.y) && isfinite(a.z), "Non-finite vertex");
    return {a.x, -a.z, a.y};
}
V3 vec(Array a) {
    require(listOf(a).count == 3, "Expected xyz");
    return {number(a[0]), number(a[1]), number(a[2])};
}
simd_float4 f4(V3 a, double w = 0) { return {float(a.x), float(a.y), float(a.z), float(w)}; }

// Same triangle-only normal tensor and nine opposing-area tests as model_guard.
void geometry(span<const Vertex> verts, span<const uint32_t> indices, bool head) {
    simd_double3x3 tensor{};
    V3 lo = vec(verts[0].pos), hi = lo;
    double mass = 0, area[9][2]{}, depth[9][2]{};
    V3 axes[9];
    for (int i = 0; i < 8; i++)
        axes[i] = {sin(i * M_PI / 8), -cos(i * M_PI / 8), 0};
    axes[8] = {0, 0, 1};
    for (size_t t = 0; t < indices.size(); t += 3) {
        V3 a = vec(verts[indices[t]].pos), b = vec(verts[indices[t + 1]].pos),
           c = vec(verts[indices[t + 2]].pos);
        V3 cross = simd_cross(b - a, c - a);
        double weight = simd_length(cross);
        if (weight == 0)
            continue;
        mass += weight;
        for (int j = 0; j < 3; j++)
            tensor.columns[j] += cross * (cross[j] / weight);
        if (!head)
            continue;
        lo = simd_min(lo, simd_min(a, simd_min(b, c)));
        hi = simd_max(hi, simd_max(a, simd_max(b, c)));
        for (int i = 0; i < 9; i++) {
            double proj = simd_dot(cross, axes[i]);
            int side = proj < 0;
            area[i][side] += abs(proj);
            depth[i][side] += abs(proj) * simd_dot((a + b + c) / 3., axes[i]);
        }
    }
    require(mass > 0, "Degenerate mesh");
    // Sylvester criterion for lambda_min(tensor / mass) >= 1 ppm.
    for (int j = 0; j < 3; j++)
        tensor.columns[j][j] -= mass * 1e-6;
    auto x = tensor.columns[0], y = tensor.columns[1];
    require(x.x > 0 && x.x * y.y > x.y * x.y && simd_determinant(tensor) > 0, "Flat face geometry");
    if (head)
        for (int i = 0; i < 9; i++) {
            require(min(area[i][0], area[i][1]) >= mass * 1e-6 &&
                        depth[i][0] / area[i][0] - depth[i][1] / area[i][1] >=
                            simd_length(hi - lo) * 1e-6,
                    "Head lacks opposing depth");
        }
}

int roleIndex(NSString *name) {
    if ([name isEqual:@"other"])
        return -1;
    if ([name isEqual:@"eyelid_crease"] || [name isEqual:@"lower_lip_accent"])
        return 11;
    NSUInteger i = [roles indexOfObject:name];
    require(i != NSNotFound, "Unknown face part");
    return int(i);
}
uint32_t membership(NSString *name) {
    int n = roleIndex(name);
    if (n < 0)
        return 0;
    uint32_t result = (1u << n) | 16384u;
    if (n == 2 || n == 3)
        result |= 1u << (n - 2);
    if (n == 13)
        result |= 4096u;
    if (n <= 7 || n == 10 || n == 11)
        result |= 2048u;
    return result;
}
struct Model {
    vector<Vertex> vertices;
    vector<uint32_t> indices;
    vector<Material> materials{{}};
    vector<Image> images;
    NSMutableArray *names = [NSMutableArray arrayWithObject:@"background"];
};

Material surface(Dict mat, uint32_t mask, const GLB &glb) {
    require(!mat[@"normalTexture"] && !mat[@"occlusionTexture"] && !mat[@"emissiveTexture"] &&
                !mat[@"emissiveFactor"] && !mat[@"alphaCutoff"] &&
                [mat[@"alphaMode"] ?: @"OPAQUE" isEqual:@"OPAQUE"] && [mat[@"doubleSided"] boolValue],
            "Expected opaque two-sided material");
    Dict p = dict(mat[@"pbrMetallicRoughness"]);
    require(!p[@"metallicRoughnessTexture"] && number(p[@"metallicFactor"]) == 0,
            "Unsupported PBR material");
    Material m { {1, 1, 1, 1}, float(number(p[@"roughnessFactor"] ?: @1)), 1, -1, mask };
    for (NSString *name in mat[@"extensions"]) {
        Dict ext = mat[@"extensions"][name];
        require([name isEqual:@"KHR_materials_specular"] && dict(ext).count == 1,
                "Unsupported specular map");
        m.specular = number(ext[@"specularFactor"]);
    }
    require(m.roughness >= 0 && m.roughness <= 1 && m.specular >= 0 && m.specular <= 1,
            "Invalid PBR factors");
    if (Array color = p[@"baseColorFactor"]) {
        require(listOf(color).count == 4, "Invalid base color");
        for (int i = 0; i < 4; i++) {
            m.color[i] = number(color[i]);
            require(m.color[i] >= 0 && m.color[i] <= 1, "Invalid color factor");
        }
        require(m.color.w == 1, "Unsupported material alpha");
    }
    if (Dict map = p[@"baseColorTexture"]) {
        require(!map[@"extensions"] && integer(map[@"texCoord"] ?: @0) == 0,
                "Unsupported texture coordinates");
        Dict tex = item(glb.doc[@"textures"], map[@"index"]);
        Dict sampler = item(glb.doc[@"samplers"], tex[@"sampler"]);
        require(integer(sampler[@"magFilter"] ?: @9729) == 9729 &&
                    integer(sampler[@"minFilter"] ?: @9987) == 9987 &&
                    integer(sampler[@"wrapS"] ?: @10497) == 10497 &&
                    integer(sampler[@"wrapT"] ?: @10497) == 10497,
                "Expected repeating linear sampler");
        m.texture = integer(tex[@"source"], 31);
        item(glb.doc[@"images"], tex[@"source"]);
    }
    return m;
}

void appendMesh(Model &m, const GLB &g, Dict node, NSString *role) {
    require(node.count == 2 && !node[@"matrix"] && !node[@"children"] && node[@"name"] && role,
            "Expected registered static world-space meshes");
    Dict mesh = item(g.doc[@"meshes"], node[@"mesh"]);
    require(listOf(mesh[@"primitives"]).count == 1 && !mesh[@"weights"], "Unsupported mesh layout");
    Dict p = mesh[@"primitives"][0];
    Dict attrs = dict(p[@"attributes"]);
    require(integer(p[@"mode"] ?: @4) == 4 && !p[@"targets"] && !p[@"extensions"] &&
                attrs.count == (attrs[@"TEXCOORD_0"] ? 3 : 2),
            "Expected indexed triangles with normals");
    auto pos = g.accessor<Pos>(attrs[@"POSITION"], 5126, @"VEC3");
    auto normals = g.accessor<Pos>(attrs[@"NORMAL"], 5126, @"VEC3");
    Material mat = surface(item(g.doc[@"materials"], p[@"material"]), membership(role), g);
    span<const UV> uv;
    if (attrs[@"TEXCOORD_0"])
        uv = g.accessor<UV>(attrs[@"TEXCOORD_0"], 5126, @"VEC2");
    require(pos.size() == normals.size() && (uv.empty() || uv.size() == pos.size()) &&
                (mat.texture < 0 || !uv.empty()),
            "Missing normal or texture coordinates");
    size_t base = m.vertices.size(), start = m.indices.size();
    require(base + pos.size() <= 5000000, "Excessive vertex count");
    for (size_t i = 0; i < pos.size(); ++i) {
        auto t = uv.empty() ? UV{} : uv[i];
        require(isfinite(t.u) && isfinite(t.v) && simd_length(vec(normals[i])) > 1e-5,
                "Invalid vertex attributes");
        m.vertices.push_back({world(pos[i]), world(normals[i]), t, uint32_t(m.materials.size())});
    }
    auto add = [&](auto values) {
        require(values.size() % 3 == 0 && m.indices.size() + values.size() <= 15000000,
                "Invalid index count");
        for (auto idx : values) {
            require(idx < pos.size(), "Invalid vertex index");
            m.indices.push_back(base + idx);
        }
    };
    auto type = integer(item(g.doc[@"accessors"], p[@"indices"])[@"componentType"]);
    if (type == 5123)
        add(g.accessor<uint16_t>(p[@"indices"], 5123, @"SCALAR"));
    else
        add(g.accessor<uint32_t>(p[@"indices"], 5125, @"SCALAR"));
    if (mat.mask)
        geometry(m.vertices, span(m.indices).subspan(start), [role isEqual:@"face"]);
    m.materials.push_back(mat);
    [m.names addObject:node[@"name"]];
}

template <class F> void parallel(size_t count, F task) {
    vector<exception_ptr> failures(count);
    auto *errors = failures.data();
    dispatch_apply(count, DISPATCH_APPLY_AUTO, ^(size_t i) {
      @autoreleasepool {
          @try {
              try {
                  task(i);
              } catch (const std::exception &) {
                  errors[i] = current_exception();
              }
          } @catch (NSException *e) {
              errors[i] = make_exception_ptr(runtime_error(text(e.reason)));
          }
      }
    });
    for (auto &error : failures)
        if (error)
            rethrow_exception(error);
}

struct View {
    Image art, ref;
    Camera camera;
    Params params;
    double scale;
    uint32_t jawStart = UINT32_MAX; // Legacy geometry uses the projection origin.
};
struct Actor {
    fs::path root;
    Dict registration;
    NSString *pin;
    Model model;
    std::array<View, views> shots;
};

void checkNames(Dict labels) {
    NSSet *all = [NSSet setWithArray:labels.allValues];
    for (NSString *key in roles)
        if (![@[ @"head", @"texture", @"jaw" ] containsObject:key])
            require([all containsObject:key], "Incomplete part registration");
    for (NSString *key in labels) {
        NSString *value = labels[key], *expected = nil;
        if ([key isEqual:@"Mouth"])
            expected = @"lip";
        if ([key isEqual:@"Lip lower"])
            expected = @"lower_lip_accent";
        if ([key hasSuffix:@".L"] || [key hasSuffix:@".R"]) {
            NSString *side = [key hasSuffix:@".L"] ? @"r" : @"l";
            NSString *name = [key substringToIndex:key.length - 2];
            if ([name isEqual:@"Crease"])
                expected = @"eyelid_crease";
            if ([name isEqual:@"Brow"])
                expected = [@"b" stringByAppendingString:side];
            if ([@[ @"Limbus", @"Iris", @"Pupil", @"Spark", @"Catchlight", @"Lower glow" ]
                    containsObject:name])
                expected = [@"i" stringByAppendingString:side];
            if ([@[ @"Sclera", @"Lower lid", @"Upper liner" ] containsObject:name] ||
                [name hasPrefix:@"Lash."])
                expected = [@"x" stringByAppendingString:side];
        }
        if (expected ||
            [@[ @"xl", @"xr", @"il", @"ir", @"bl", @"br", @"lip", @"eyelid_crease", @"lower_lip_accent" ]
                containsObject:value])
            require([expected isEqual:value], "Inconsistent eye or mouth definition");
    }
}

void loadModel(Actor &a) {
    Dict reg = a.registration;
    require([reg[@"source"][@"file"] hasSuffix:@".glb"], "Expected registered GLB");
    __attribute__((objc_precise_lifetime)) NSData *blob = pinned(a.root, dict(reg[@"source"]));
    GLB g(bytes(blob));
    Dict labels = dict(reg[@"objects"]);
    checkNames(labels);
    Array nodes = listOf(g.doc[@"nodes"]),
          scene = listOf(item(g.doc[@"scenes"], g.doc[@"scene"])[@"nodes"]);
    require(nodes.count && nodes.count <= 255 && scene.count == nodes.count &&
                labels.count == nodes.count,
            "Expected 1..255 registered scene meshes");
    Array images = listOf(g.doc[@"images"]);
    require(images.count > 0 && images.count <= 32, "Too many embedded textures");
    a.model.images.resize(images.count);
    auto decodeMaps = async(launch::async, [&] {
        parallel(images.count, [&](size_t i) {
            Dict im = dict(images[i]);
            require(!im[@"uri"] && [im[@"mimeType"] isEqual:@"image/png"], "Expected embedded RGB PNG");
            a.model.images[i] = decode(g.view(im[@"bufferView"]), false, true);
        });
    });
    size_t nVertices = 0, nIndices = 0;
    for (Dict mesh in listOf(g.doc[@"meshes"])) {
        for (Dict primitive in listOf(mesh[@"primitives"])) {
            nVertices +=
                integer(item(g.doc[@"accessors"], primitive[@"attributes"][@"POSITION"])[@"count"]);
            nIndices += integer(item(g.doc[@"accessors"], primitive[@"indices"])[@"count"]);
        }
    }
    require(nVertices <= 5000000 && nIndices <= 15000000, "Excessive mesh size");
    a.model.vertices.reserve(nVertices);
    a.model.indices.reserve(nIndices);
    set<string> used;
    for (id nodeIndex in scene) {
        Dict node = dict(item(nodes, nodeIndex));
        require(used.insert(text(node[@"name"])).second, "Duplicate scene object");
        appendMesh(a.model, g, node, labels[node[@"name"]]);
    }
    decodeMaps.get();
}

Camera cameraFor(Dict reg, Dict cam, int index, int w, int h) {
    Array b = listOf(reg[@"basis"]);
    require(b.count == 3, "Expected three basis vectors");
    simd_double3x3 basis = {vec(b[0]), vec(b[1]), vec(b[2])};
    for (int i = 0; i < 3; i++)
        for (int j = 0; j < 3; j++)
            require(abs(simd_dot(basis.columns[i], basis.columns[j]) - double(i == j)) < 1e-6,
                    "Invalid head basis");
    require(simd_determinant(basis) > 0, "Mirrored basis");
    double yaw = number(cam[@"yaw"]), pitch = number(cam[@"pitch"]), roll = number(cam[@"roll"]);
    double ppm = number(cam[@"pixels_per_mm"]);
    require(abs(remainder(yaw - index * 45., 360.)) < 22.5 && abs(pitch) <= 35 && abs(roll) <= 30 &&
                ppm > 0 && ppm < 1e5,
            "Invalid camera");
    auto rx = simd_quaternion(M_PI_2 + pitch * M_PI / 180, V3{1, 0, 0});
    auto ry = simd_quaternion(-yaw * M_PI / 180, V3{0, 1, 0});
    auto rz = simd_quaternion(-roll * M_PI / 180, V3{0, 0, 1});
    auto axes = simd_mul(basis, simd_matrix3x3(simd_mul(rx, simd_mul(ry, rz))));
    return {f4(axes.columns[0], 0),
            f4(axes.columns[1], 0),
            f4(axes.columns[2], 0),
            f4(vec(reg[@"center"]), ppm * 1000),
            {float(w), float(h), float(number(cam[@"x"])), float(number(cam[@"y"]))}};
}

void loadView(Actor &a, int i) {
    Dict reg = a.registration, row = dict(reg[@"views"][directions[i]]);
    Dict art = dict(row[@"panel"]), ref = dict(row[@"reference_parts"]), cam = dict(row[@"camera"]);
    require([ref[@"image_sha256"] isEqual:art[@"sha256"]] &&
                [ref[@"definition"] isEqual:reg[@"part_definition"]],
            "Unbound reference mask");
    require([row[@"reviewed"] isKindOfClass:NSNumber.class] &&
                CFGetTypeID((__bridge CFTypeRef)row[@"reviewed"]) == CFBooleanGetTypeID(),
            "Expected a review boolean");
    require([@[ @"original", @"approved_design", @"generated_draft" ] containsObject:row[@"origin"]],
            "Invalid reference origin");
    for (NSString *name in dict(row[@"hidden"])) {
        require([roles containsObject:name] && !text(row[@"hidden"][name]).empty(),
                "Invalid hidden region");
    }
    auto &v = a.shots[i];
    v.art = decode(bytes(pinned(a.root, art)));
    v.ref = decode(bytes(pinned(a.root, ref)), true);
    uint32_t w = v.art.w, h = v.art.h;
    require(w == v.ref.w && h == v.ref.h && [row[@"crop"] isEqual:@[ @0, @0, @(w), @(h) ]],
            "Expected registered full study frame");
    if ([reg[@"lines"] isEqual:faceBorder]) {
        NSNumber *start = row[@"jaw_start_y"];
        require([start isKindOfClass:NSNumber.class] &&
                    CFGetTypeID((__bridge CFTypeRef)start) == CFNumberGetTypeID() &&
                    !CFNumberIsFloatType((__bridge CFNumberRef)start),
                "Expected integer jaw_start_y");
        v.jawStart = integer(start, h - 1);
    } else {
        require(!row[@"jaw_start_y"], "Unexpected jaw_start_y for legacy geometry");
    }
    auto *m = reinterpret_cast<const uint16_t *>(v.ref.data.data());
    for (size_t j = 0; j < w * h; ++j) {
        uint16_t bits = m[j];
        require(!(bits & 0x8000) && (!bits || (bits & 16384)) && (!(bits & 8192) || (bits & 4096)) &&
                    (!(bits & 1024) || (bits & 2048)) && (!(bits & 4) || (bits & 1)) &&
                    (!(bits & 8) || (bits & 2)),
                "Invalid reference part mask");
        if (v.jawStart != UINT32_MAX) {
            uint32_t x = j % w, y = j / w;
            bool jaw = y >= v.jawStart && (bits & 2048) &&
                       (!x || x + 1 == w || !y || y + 1 == h ||
                        !(m[j - 1] & m[j + 1] & m[j - w] & m[j + w] & 2048));
            require(bool(bits & 1024) == jaw, "Reference jaw differs from lower face border");
        }
    }
    v.scale = number(cam[@"samples_per_pixel"]);
    require(v.scale >= 1 && v.scale <= 8, "Invalid native scale");
    v.camera = cameraFor(reg, cam, i, w, h);
    v.params = {w, h, 0x2400, {}};
    double radius = 2 * v.scale;
    for (int y = 0; y <= int(radius); y++)
        v.params.span[y] = int(sqrt(max(0., radius * radius - y * y)));
}

void loadActor(Actor &a, const fs::path &path) {
    a.root = path.parent_path();
    NSData *data = readFile(path);
    a.pin = hashBytes(bytes(data));
    NSString *allowed = NSProcessInfo.processInfo.environment[@"ASTRALLY_FACE_PINS"];
    require([[allowed componentsSeparatedByString:@","] containsObject:a.pin], "Missing verifier pin");
    Dict reg = a.registration = parse(data);
    require([reg[@"version"] isEqual:@"astrally.face-registration/1"] &&
                [reg[@"projection"] isEqual:@"study"] &&
                ([reg[@"lines"] isEqual:@"geometry"] || [reg[@"lines"] isEqual:faceBorder]) &&
                [reg[@"part_definition"] isEqual:@"eye-opening-mouth-line/1"] &&
                integer(reg[@"frame"]) == 1 && dict(reg[@"views"]).count == views,
            "Expected a registered static studio study");
    if ([reg[@"lines"] isEqual:faceBorder])
        require(![dict(reg[@"objects"]).allValues containsObject:@"jaw"],
                "Face border geometry cannot include jaw ink");
    require([hashBytes(bytes(readFile(a.root / "front.png"))) isEqual:reg[@"artwork_sha256"]],
            "Changed source artwork");
    auto model = async(launch::async, [&] {
        @autoreleasepool {
            loadModel(a);
        }
    });
    parallel(views, [&](size_t i) { loadView(a, int(i)); });
    model.get();
    set<string> seen;
    for (auto &v : a.shots) {
        require(v.art.w == a.shots[0].art.w && v.art.h == a.shots[0].art.h &&
                    abs(v.camera.center.w - a.shots[0].camera.center.w) <= .001f,
                "Changed study framing");
        require(seen.insert(text(hashBytes(v.art.data))).second, "Reused reference image");
    }
}

struct GPU {
    id<MTLDevice> device;
    id<MTLCommandQueue> queue;
    id<MTLRenderPipelineState> raster;
    id<MTLDepthStencilState> depth;
    Pipeline resolve, partsPass, boundary, score, inspect;
    double openSeconds = 0;
    void init() {
        auto before = Clock::now();
        // Headless jobs do not need display selection or a window server.
        for (id<MTLDevice> candidate in MTLCopyAllDevices()) {
            if (candidate.hasUnifiedMemory && [candidate supportsTextureSampleCount:4]) {
                device = candidate;
                break;
            }
        }
        require(device != nil, "Expected a unified-memory Metal device with 4x MSAA");
        queue = [device newCommandQueue];
        openSeconds = elapsed(before);
        unsigned long size = 0;
        auto *data = getsectiondata(&_mh_execute_header, "__TEXT", "__glbmetal", &size);
        require(data && size, "Missing embedded Metal source");
        auto binary = dispatch_data_create(data, size, dispatch_get_global_queue(0, 0),
                                           DISPATCH_DATA_DESTRUCTOR_DEFAULT);
        NSError *error = nil;
        id<MTLLibrary> lib = [device newLibraryWithData:binary error:&error];
        if (!lib)
            throw runtime_error(text(error.localizedDescription));
        auto cfg = [MTLRenderPipelineDescriptor new];
        cfg.vertexFunction = [lib newFunctionWithName:@"projectGLB"];
        cfg.fragmentFunction = [lib newFunctionWithName:@"shadeGLB"];
        cfg.rasterSampleCount = 4;
        cfg.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA8Unorm_sRGB;
        cfg.colorAttachments[1].pixelFormat = MTLPixelFormatR8Uint;
        cfg.depthAttachmentPixelFormat = MTLPixelFormatDepth32Float;
        auto rasterFuture = async(launch::async, [&] {
            @autoreleasepool {
                NSError *err = nil;
                raster = [device newRenderPipelineStateWithDescriptor:cfg error:&err];
                if (!raster)
                    throw runtime_error(text(err.localizedDescription));
            }
        });
        auto depthDesc = [MTLDepthStencilDescriptor new];
        depthDesc.depthCompareFunction = MTLCompareFunctionLess;
        depthDesc.depthWriteEnabled = YES;
        depth = [device newDepthStencilStateWithDescriptor:depthDesc];
        auto kernel = [&](NSString *name) {
            NSError *e = nil;
            auto pipe = [device newComputePipelineStateWithFunction:[lib newFunctionWithName:name]
                                                              error:&e];
            if (!pipe)
                throw runtime_error(text(e.localizedDescription));
            return pipe;
        };
        parallel(5, [&](size_t i) {
            switch (i) {
            case 0:
                resolve = kernel(@"resolveGLB");
                break;
            case 1:
                partsPass = kernel(@"partsGLB");
                break;
            case 2:
                boundary = kernel(@"boundary");
                break;
            case 3:
                score = kernel(@"score");
                break;
            case 4:
                inspect = kernel(@"inspectGLB");
                break;
            }
        });
        rasterFuture.get();
    }
    Buffer buffer(size_t n, const void *p = nullptr) const {
        require(n && n <= device.maxBufferLength, "Invalid GPU buffer size");
        auto b = p ? [device newBufferWithBytes:p length:n options:MTLResourceStorageModeShared]
                   : [device newBufferWithLength:n options:MTLResourceStorageModeShared];
        require(b, "Could not allocate Metal buffer");
        return b;
    }
    Texture target(int w, int h, MTLPixelFormat format) const {
        auto d = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:format
                                                                    width:w * 2
                                                                   height:h
                                                                mipmapped:NO];
        d.textureType = MTLTextureType2DMultisample;
        d.sampleCount = 4;
        d.storageMode = MTLStorageModePrivate;
        d.usage = MTLTextureUsageRenderTarget |
                  (format == MTLPixelFormatDepth32Float ? 0 : MTLTextureUsageShaderRead);
        auto texture = [device newTextureWithDescriptor:d];
        require(texture, "Unsupported Metal target");
        return texture;
    }
};

struct Output {
    Buffer raw, rgba, paired, lines, overlay, counts, stats;
};
struct Draw {
    double submitted = 0, completed = 0;
    Buffer vertices, indices, materials, owner, edges;
    Texture textures[32], color, object, depth;
    Output outputs[views];
    id<MTLCommandBuffer> cmd;
    void encode(const GPU &gpu, const Actor &a);
};

void dispatchKernel(id<MTLComputeCommandEncoder> enc, Pipeline p, size_t n) {
    [enc setComputePipelineState:p];
    [enc dispatchThreads:MTLSizeMake(n, 1, 1) threadsPerThreadgroup:MTLSizeMake(128, 1, 1)];
    [enc endEncoding];
}
void Draw::encode(const GPU &gpu, const Actor &a) {
    const Model &m = a.model;
    const auto &params = a.shots[0].params;
    size_t n = params.w * params.h;
    require(n <= 3000000 && params.w <= 8192 && params.h <= 16384, "Study exceeds GPU budget");
    vertices = gpu.buffer(m.vertices.size() * sizeof(Vertex), m.vertices.data());
    indices = gpu.buffer(m.indices.size() * 4, m.indices.data());
    materials = gpu.buffer(m.materials.size() * sizeof(Material), m.materials.data());
    owner = gpu.buffer(n * 4);
    edges = gpu.buffer(n * 4);
    color = gpu.target(params.w, params.h, MTLPixelFormatRGBA8Unorm_sRGB);
    object = gpu.target(params.w, params.h, MTLPixelFormatR8Uint);
    depth = gpu.target(params.w, params.h, MTLPixelFormatDepth32Float);
    cmd = [gpu.queue commandBuffer];
    auto blit = [cmd blitCommandEncoder];
    for (size_t j = 0; j < m.images.size(); j++) {
        auto &im = m.images[j];
        auto desc =
            [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm_sRGB
                                                               width:im.w
                                                              height:im.h
                                                           mipmapped:YES];
        desc.storageMode = MTLStorageModeShared;
        desc.usage = MTLTextureUsageShaderRead;
        textures[j] = [gpu.device newTextureWithDescriptor:desc];
        require(textures[j], "Texture creation failed");
        [textures[j] replaceRegion:MTLRegionMake2D(0, 0, im.w, im.h)
                       mipmapLevel:0
                         withBytes:im.data.data()
                       bytesPerRow:im.w * 4];
        [blit generateMipmapsForTexture:textures[j]];
    }
    [blit endEncoding];
    for (int i = 0; i < views; i++) {
        const auto &v = a.shots[i];
        const auto &cam = v.camera;
        auto &out = outputs[i];
        auto pass = [MTLRenderPassDescriptor renderPassDescriptor];
        for (int j = 0; j < 2; j++) {
            auto dst = pass.colorAttachments[j];
            dst.texture = j ? object : color;
            dst.loadAction = MTLLoadActionClear;
            dst.storeAction = MTLStoreActionStore;
            dst.clearColor = MTLClearColorMake(0, 0, 0, 0);
        }
        pass.depthAttachment.texture = depth;
        pass.depthAttachment.loadAction = MTLLoadActionClear;
        pass.depthAttachment.clearDepth = 1;
        pass.depthAttachment.storeAction = MTLStoreActionDontCare;
        auto r = [cmd renderCommandEncoderWithDescriptor:pass];
        [r setRenderPipelineState:gpu.raster];
        [r setDepthStencilState:gpu.depth];
        [r setFrontFacingWinding:MTLWindingCounterClockwise];
        [r setCullMode:MTLCullModeNone];
        [r setVertexBuffer:vertices offset:0 atIndex:0];
        [r setVertexBytes:&cam length:sizeof(cam) atIndex:1];
        [r setFragmentBytes:&cam length:sizeof(cam) atIndex:1];
        [r setFragmentBuffer:materials offset:0 atIndex:2];
        for (int j = 0; j < 32; j++)
            [r setFragmentTexture:(j < m.images.size() ? textures[j] : textures[0]) atIndex:j];
        [r drawIndexedPrimitives:MTLPrimitiveTypeTriangle
                      indexCount:m.indices.size()
                       indexType:MTLIndexTypeUInt32
                     indexBuffer:indices
               indexBufferOffset:0];
        [r endEncoding];
        auto ref = gpu.buffer(n * 2, v.ref.data.data()), art = gpu.buffer(n * 4, v.art.data.data());
        out.rgba = gpu.buffer(n * 4);
        out.raw = gpu.buffer(n * 8);
        out.paired = gpu.buffer(n * 4);
        out.lines = gpu.buffer(n * 2);
        out.overlay = gpu.buffer(n * 4);
        out.counts = gpu.buffer(6 * parts * 4);
        out.stats = gpu.buffer(12);
        memset(out.counts.contents, 0, 6 * parts * 4);
        uint32_t initial[] = {0, 255, 0};
        memcpy(out.stats.contents, initial, 12);
        auto e = [cmd computeCommandEncoder];
        [e setTexture:color atIndex:0];
        [e setTexture:object atIndex:1];
        [e setBuffer:materials offset:0 atIndex:0];
        [e setBuffer:out.raw offset:0 atIndex:1];
        [e setBuffer:out.rgba offset:0 atIndex:2];
        [e setBuffer:owner offset:0 atIndex:3];
        dispatchKernel(e, gpu.resolve, n);
        e = [cmd computeCommandEncoder];
        [e setBuffer:owner offset:0 atIndex:0];
        [e setBuffer:ref offset:0 atIndex:1];
        [e setBuffer:out.paired offset:0 atIndex:2];
        [e setBytes:&cam length:sizeof(cam) atIndex:3];
        [e setBuffer:out.lines offset:0 atIndex:4];
        [e setBytes:&v.jawStart length:sizeof(v.jawStart) atIndex:5];
        dispatchKernel(e, gpu.partsPass, n);
        for (int stage = 0; stage < 2; ++stage) {
            e = [cmd computeCommandEncoder];
            [e setBuffer:out.paired offset:0 atIndex:0];
            [e setBuffer:edges offset:0 atIndex:1];
            [e setBytes:&v.params length:sizeof(v.params) atIndex:2];
            if (stage)
                [e setBuffer:out.counts offset:0 atIndex:3];
            dispatchKernel(e, stage ? gpu.score : gpu.boundary, stage ? ((n + 127) / 128) * 128 : n);
        }
        e = [cmd computeCommandEncoder];
        [e setBuffer:out.rgba offset:0 atIndex:0];
        [e setBuffer:art offset:0 atIndex:1];
        [e setBuffer:edges offset:0 atIndex:2];
        [e setBuffer:out.paired offset:0 atIndex:3];
        [e setBuffer:out.overlay offset:0 atIndex:4];
        [e setBuffer:out.stats offset:0 atIndex:5];
        dispatchKernel(e, gpu.inspect, n);
    }
    [cmd commit];
}

struct Evidence {
    NSData *contents = nil;
    NSString *digest = nil;
};
using Expected = std::array<std::array<Evidence, 5>, views>;
static constexpr const char *suffixes[] = {".rgba", ".ids", ".masks", ".lines", ".overlay"};
static constexpr size_t strides[] = {4, 8, 4, 2, 4};

void readEvidence(const fs::path &folder, Expected &expected, size_t pixels) {
    parallel(views, [&](size_t i) {
        for (int j = 0; j < 5; j++) {
            auto &e = expected[i][j];
            auto path = folder / (text(directions[i]) + suffixes[j]);
            require(fs::file_size(path) == pixels * strides[j], "Incorrect evidence size");
            e.contents = readFile(path, true);
            e.digest = hashBytes(bytes(e.contents));
        }
    });
}

NSString *artifact(Buffer b, const fs::path &file, const Evidence &e) {
    if (e.contents) {
        require(e.contents.length == b.length && !memcmp(e.contents.bytes, b.contents, b.length),
                "Regenerated bytes differ: " + file.string());
        return e.digest;
    }
    NSData *d = [NSData dataWithBytesNoCopy:b.contents length:b.length freeWhenDone:NO];
    require([d writeToFile:ns(file.string()) options:NSDataWritingWithoutOverwriting error:nullptr],
            "Failed to save " + file.string());
    return hashBytes(bytes(d));
}

id metric(const uint32_t *c, bool line) {
    auto [overlap, total, na, nb, ha, hb] = std::array{c[0], c[1], c[2], c[3], c[4], c[5]};
    if (!na && !nb)
        return NSNull.null;
    require(ha <= na && hb <= nb && na <= total && nb <= total && overlap <= total,
            "Invalid GPU counts");
    double recall = na ? double(ha) / na : 0, precision = nb ? double(hb) / nb : 0;
    double f1 = precision + recall > 0 ? 2 * precision * recall / (precision + recall) : 0;
    return @{
        @"f1" : @(f1),
        @"recall" : @(recall),
        @"precision" : @(precision),
        @"ref" : @(na),
        @"cg" : @(nb),
        @"iou" : line ? (id)NSNull.null : @(double(overlap) / total),
        @"passed" : @(f1 >= 0.95)
    };
}

Dict scoreView(const Actor &a, int index, const Output &out, NSMutableArray *failures) {
    NSString *name = directions[index];
    Dict row = a.registration[@"views"][name];
    Dict hidden = row[@"hidden"];
    auto fail = [&](NSString *reason) {
        [failures addObject:[NSString stringWithFormat:@"%@.%@", name, reason]];
    };
    if ([row[@"origin"] isEqual:@"generated_draft"] || ![row[@"reviewed"] isEqual:@YES])
        fail(@"unreviewed");
    auto *counts = static_cast<const uint32_t *>(out.counts.contents);
    NSMutableDictionary *scores = [NSMutableDictionary dictionary];
    bool mandatory[parts] = {};
    mandatory[12] = mandatory[13] = mandatory[14] = true;
    if (index == 0) {
        for (int j = 0; j < parts; j++)
            mandatory[j] = j != 8 && j != 9;
        for (int s = 0; s < 2; s++)
            if (hidden[roles[s]] && hidden[roles[s + 2]] && hidden[roles[s + 4]])
                mandatory[s] = mandatory[s + 2] = mandatory[s + 4] = false;
        if (!counts[2] && !counts[8])
            fail(@"visible_eye");
    }
    if (index == 1 || index == 2 || index == 6 || index == 7) {
        mandatory[10] = mandatory[11] = mandatory[7] = mandatory[6] = true;
        if (!(counts[2] && counts[14] && counts[26]) && !(counts[8] && counts[20] && counts[32]))
            fail(@"visible_eye");
    }
    for (int j = 0; j < parts; j++) {
        NSString *role = roles[j];
        id m = metric(counts + 6 * j, j == 10 || j == 13);
        scores[role] = m;
        if (m == NSNull.null) {
            if (mandatory[j] || !hidden[role])
                fail([role stringByAppendingString:@".missing"]);
        } else if (![m[@"passed"] boolValue] || hidden[role])
            fail(role);
    }
    return scores;
}

Dict finish(const Actor &a, const Draw &draw, const fs::path &folder, bool capture,
            const Expected &expected) {
    require(draw.cmd.status == MTLCommandBufferStatusCompleted, "Metal rendering failed");
    if (capture)
        require(fs::create_directory(folder), "Output exists");
    NSMutableDictionary *files = [NSMutableDictionary dictionary],
                        *scores = [NSMutableDictionary dictionary];
    NSMutableArray *failures = [NSMutableArray array];
    std::array<Dict, views> pins{};
    parallel(views, [&](size_t i) {
        const auto &o = draw.outputs[i];
        auto *stats = static_cast<const uint32_t *>(o.stats.contents);
        require(stats[1] < stats[2], "Empty or uniform head");
        auto check = [&](Buffer b, int j) {
            return artifact(b, folder / (text(directions[i]) + suffixes[j]), expected[i][j]);
        };
        pins[i] = @{
            @"rgba" : check(o.rgba, 0),
            @"visible" : check(o.raw, 1),
            @"masks" : check(o.paired, 2),
            @"lines" : check(o.lines, 3),
            @"overlay" : check(o.overlay, 4),
            @"different_pixels" : @(stats[0])
        };
    });
    set<string> seen;
    for (int i = 0; i < views; i++) {
        require(seen.insert(text(pins[i][@"rgba"])).second, "Repeated render");
        files[directions[i]] = pins[i];
        scores[directions[i]] = scoreView(a, i, draw.outputs[i], failures);
    }
    bool edgePass = failures.count == 0;
    [failures addObject:@"study projection is diagnostic only"];
    auto &p = a.shots[0].params;
    bool exact = true;
    for (NSString *name in directions)
        exact &= [files[name][@"different_pixels"] unsignedIntValue] == 0;
    Dict record = @{
        @"exact" : @(exact),
        @"edge_checks_passed" : @(edgePass),
        @"version" : @"astrally.glb-face/1",
        @"engine_sha256" : engineHash,
        @"actor" : a.registration[@"actor"],
        @"registration_sha256" : a.pin,
        @"source_sha256" : a.registration[@"source"][@"sha256"],
        @"objects" : a.model.names,
        @"triangles" : @(a.model.indices.size() / 3),
        @"width" : @(p.w),
        @"height" : @(p.h),
        @"samples" : @8,
        @"frame" : @1,
        @"coverage" : @0.5,
        @"lines" : a.registration[@"lines"],
        @"threshold" : @0.95,
        @"tolerance_px" : @2,
        @"files" : files,
        @"views" : scores,
        @"failures" : failures,
        @"diagnostic_only" : @YES,
        @"passed" : @NO,
        @"art_approved" : @NO
    };
    auto path = folder / "record.json";
    NSData *payload = serialize(record);
    if (capture)
        require([payload writeToFile:ns(path.string())
                             options:NSDataWritingWithoutOverwriting
                               error:nullptr],
                "Cannot save verification record");
    else
        require([payload isEqualToData:readFile(path)], "Stale or altered GLB render record");
    return @{
        @"actor" : a.registration[@"actor"],
        @"record_sha256" : hashBytes(bytes(payload)),
        @"submitted_seconds" : @(draw.submitted),
        @"completed_seconds" : @(draw.completed),
        @"gpu_ms" : @((draw.cmd.GPUEndTime - draw.cmd.GPUStartTime) * 1000),
        @"provenance_verified" : @(!capture),
        @"passed" : @NO,
        @"art_approved" : @NO
    };
}

int execute(int argc, char **argv) {
    auto start = Clock::now();
    GPU gpu;
    auto init = async(launch::async, [&] {
        @autoreleasepool {
            gpu.init();
            return elapsed(start);
        }
    });
    require(argc >= 4 && argc <= 5,
            "Usage: face-glb --capture|--verify DIR REGISTRATION [REGISTRATION]");
    bool capture = string(argv[1]) == "--capture";
    require(capture || string(argv[1]) == "--verify", "Invalid operation");
    fs::path out = fs::absolute(argv[2]).lexically_normal();
    require(capture ? !fs::exists(out) : fs::is_directory(out),
            "Expected fresh output or existing capture");
    // argv[0] can be a bare command on PATH. Pin the binary chosen by dyld.
    uint32_t pathSize = 0;
    _NSGetExecutablePath(nullptr, &pathSize);
    vector<char> executable(pathSize);
    require(pathSize && _NSGetExecutablePath(executable.data(), &pathSize) == 0,
            "Cannot locate running GLB verifier");
    engineHash = hashBytes(bytes(readFile(fs::canonical(executable.data()))));
    directions = @[
        @"front", @"front_right", @"right", @"back_right", @"back", @"back_left", @"left", @"front_left"
    ];
    roles = @[
        @"xl", @"xr", @"il", @"ir", @"bl", @"br", @"nose", @"lip", @"el", @"er", @"jaw", @"face",
        @"hair", @"texture", @"head"
    ];
    int count = argc - 3;
    Actor actors[2];
    Draw draws[2];
    auto load = async(launch::async, [&] {
        parallel(count,
                 [&](size_t i) { loadActor(actors[i], fs::absolute(argv[i + 3]).lexically_normal()); });
        return elapsed(start);
    });
    double startup = init.get(), loading = load.get();
    if (count == 2)
        require(![actors[0].pin isEqual:actors[1].pin], "Repeated registration");
    if (capture)
        require(fs::create_directories(out), "Cannot create output directory");
    std::array<Dict, 2> results{};
    parallel(count, [&](size_t i) {
        draws[i].encode(gpu, actors[i]);
        draws[i].submitted = elapsed(start);
        Expected expected{};
        if (!capture) {
            auto &v = actors[i].shots.front();
            readEvidence(out / to_string(i), expected, size_t(v.art.w) * v.art.h);
        }
        [draws[i].cmd waitUntilCompleted];
        draws[i].completed = elapsed(start);
        results[i] = finish(actors[i], draws[i], out / to_string(i), capture, expected);
    });
    Dict report = @{
        @"version" : @"astrally.glb-face-run/1",
        @"device" : gpu.device.name,
        @"engine_sha256" : engineHash,
        @"operation" : ns(argv[1]),
        @"directions" : @(count * views),
        @"device_seconds" : @(gpu.openSeconds),
        @"init_seconds" : @(startup),
        @"load_seconds" : @(loading),
        @"elapsed_seconds" : @(elapsed(start)),
        @"actors" : [NSArray arrayWithObjects:results.data() count:count],
        @"provenance_verified" : @(!capture),
        @"passed" : @NO,
        @"art_approved" : @NO
    };
    NSData *data = serialize(report);
    fwrite(data.bytes, 1, data.length, stdout);
    puts("");
    return capture ? 0 : 1;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        @try {
            try {
                return execute(argc, argv);
            } catch (const exception &ex) {
                fprintf(stderr, "face-glb: %s\n", ex.what());
            }
        } @catch (NSException *ex) {
            fprintf(stderr, "face-glb: %s\n", ex.reason.UTF8String);
        }
        return 2;
    }
}
