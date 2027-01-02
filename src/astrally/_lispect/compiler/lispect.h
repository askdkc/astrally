// Runtime ABI shared by the trusted seed and Lispect's own code generator.
#ifndef LISPECT_H
#define LISPECT_H
#define _DARWIN_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#if !defined(__APPLE__) && !defined(_WIN32) && !defined(_XOPEN_SOURCE)
#define _XOPEN_SOURCE 700
#endif
#include <errno.h>
#include <inttypes.h>
#include <limits.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#include <conio.h>
#include <locale.h>
#include <wchar.h>
#else
#include <sys/wait.h>
#include <unistd.h>
#include <termios.h>
#endif

typedef struct Object Object;
typedef struct {
    int64_t n;
    Object *o;
    const char *literal;
} V;
typedef V (*Code)(V, V *);
struct Object {
    Object *next, *gray;
    bool marked, fixed;
    size_t bytes, len, capacity, textlen;
    V label, *items;
    union { Code code; int64_t head, loan; };
#ifdef LISPECT_MLX
    void *payload;
    void (*release)(void *);
#endif
    char data[];
};
static V num(int64_t n) { return (V){.n = n}; }
static V lit(const char *s) { return (V){.literal = s}; }
static V ref(Object *o) { return (V){.o = o}; }
static const char *str(V v) { return v.o ? v.o->data : v.literal; }
static char *diagnostic_file;
static int64_t diagnostic_line;
static bool diagnostic_json;
static V p_location(V file, V line, V json) {
    if (*str(file)) {
        free(diagnostic_file);
        diagnostic_file = strdup(str(file));
    }
    diagnostic_line = line.n;
    diagnostic_json = json.n;
    return num(0);
}
static void json_string(const char *s) {
    fputc('"', stderr);
    for (const unsigned char *p = (const unsigned char *)s; *p; ++p) {
        if (*p < 32) fprintf(stderr, "\\u%04x", *p);
        else {
            if (*p == '"' || *p == '\\') fputc('\\', stderr);
            fputc(*p, stderr);
        }
    }
    fputc('"', stderr);
}
static _Noreturn void die(const char *msg) {
    (void)fflush(stdout);
    if (diagnostic_json) {
        size_t n = !strncmp(msg, "E_", 2) ? strspn(msg, "ABCDEFGHIJKLMNOPQRSTUVWXYZ_") : 0;
        fputs("{\"ok\":false,\"file\":", stderr);
        json_string(diagnostic_file ? diagnostic_file : "");
        fprintf(stderr, ",\"line\":%" PRId64 ",\"column\":%d,\"code\":\"%.*s\",\"message\":",
                diagnostic_line, diagnostic_line > 0, n ? (int)n : 8, n ? msg : "E_SYNTAX");
        if (n && msg[n] == ':') {
            msg += n + 1;
            if (*msg == ' ') ++msg;
        }
        json_string(msg);
        fputs("}\n", stderr);
    } else fprintf(stderr, "lispect: %s\n", msg);
    exit(1);
}
// A following read or external process can observe previous stdout bytes.
static void publish_stdout(void) {
    if (fflush(stdout) == EOF || ferror(stdout)) die("stdout write failed");
}
static V p_error(V msg) { die(str(msg)); }
// Only checked numeric leaves are callable in a library. A guard failure
// returns a tagged error to its wrapper, never exit() into the Python process.
#ifdef LISPECT_SHARED
#define LP_FAIL(msg) return (msg)
#else
#define LP_FAIL(msg) p_error(msg)
#endif
static int nargs;
static char **args;

#define ROOTS (1u << 20)
// Generated code spills managed values into exact roots before the next
// allocation. The caller owns argument and closure roots until leave returns.
// A runtime primitive may allocate once before publishing its new object.
static V roots[ROOTS];
static size_t top, live, used, collections, depth, threshold = 262144;
static void clear(V *s, size_t n) { memset(s, 0, n * sizeof(V)); }
static Object *heap, *gray;
static V *enter(size_t n) {
    if (++depth > 1024)
        die("E_LIMIT: call depth exceeded");
    if (n > ROOTS - top)
        die("root stack exhausted");
    V *s = roots + top;
    top += n;
    memset(s, 0, n * sizeof(V));
    return s;
}
static V leave(V *s, V result) {
    depth--;
    top = (size_t)(s - roots);
    return result;
}
static void shade(V v) {
    Object *o = v.o;
    if (o && !o->marked) {
        o->marked = true;
        o->gray = gray;
        gray = o;
    }
}
// Intrusive gray stack. Marking a deep graph needs no C recursion or
// auxiliary allocations, and the mark bit breaks cycles.
static V p_gc(void) {
    for (size_t i = 0; i < top; i++)
        shade(roots[i]);
    while (gray) {
        Object *o = gray;
        gray = o->gray;
        shade(o->label);
        for (size_t i = 0; i < o->len; i++)
            shade(o->items[i]);
    }
    Object **p = &heap;
    while (*p) {
        Object *o = *p;
        if (o->marked) {
            o->marked = false;
            p = &o->next;
        } else {
            *p = o->next;
            used -= o->bytes;
            live--;
#ifdef LISPECT_MLX
            if (o->release) o->release(o->payload);
#endif
            if (!o->fixed)
                free(o->items);
            free(o);
        }
    }
    threshold = used * 2 + 262144;
    collections++;
    return num(0);
}
static V p_live(void) { return num(live); }
static V p_cycles(void) { return num(collections); }
static Object *alloc_obj(size_t extra) {
#ifdef LISPECT_GC_STRESS
    p_gc();
#else
    if (used >= threshold)
        p_gc();
#endif
    if (extra > SIZE_MAX - sizeof(Object))
        die("object too large");
    size_t n = sizeof(Object) + extra;
    Object *o = (Object *)calloc(1, n);
    if (!o)
        die("out of memory");
    o->textlen = extra ? extra - 1 : 0;
    o->bytes = n;
    used += n;
    live++;
    o->next = heap;
    heap = o;
    return o;
}
static V p_node(V label) {
    Object *o = alloc_obj(0);
    o->label = label;
    return ref(o);
}
static int64_t generation;
static Object *node_access(V v, bool write) {
    int64_t loan = v.o->loan;
    if ((loan > 0 && write) || ((loan < 0 || v.n) && v.n != loan))
        die("E_BORROW: conflicting or expired node access");
    return v.o;
}
static V p_shared(V v) {
    Object *o = node_access(v, false);
    if (o->loan < 0 || o->loan == INT64_MAX) die("E_BORROW: invalid shared borrow");
    ++o->loan;
    return ref(o);
}
static V p_exclusive(V v) {
    Object *o = node_access(v, true);
    if (o->loan || generation == INT64_MIN) die("E_BORROW: invalid exclusive borrow");
    v.n = o->loan = --generation;
    return v;
}
static V p_unborrow(V v) {
    Object *o = node_access(v, false);
    if (!o->loan) die("E_BORROW: inactive borrow");
    o->loan = o->loan < 0 ? 0 : o->loan - 1;
    return num(0);
}
static V p_same(V a, V b) { return num(a.o == b.o); }
static V p_tag(V x) { return node_access(x, false)->label; }
static V p_retag(V x, V label) {
    node_access(x, true)->label = label;
    return num(0);
}
static V p_size(V x) { return num(node_access(x, false)->len); }
static V p_at(V x, V i) {
    if ((uint64_t)i.n >= node_access(x, false)->len)
        die("node index out of range");
    return x.o->items[i.n];
}
static V p_push(V x, V v) {
    Object *o = node_access(x, true);
    if (o->len == o->capacity) {
        if (o->fixed)
            die("cannot grow fixed object");
        size_t cap = o->capacity ? o->capacity * 2 : 4;
        if (cap <= o->capacity || cap > (SIZE_MAX - sizeof(Object)) / sizeof(V))
            die("node too large");
        V *a = (V *)realloc(o->items, cap * sizeof(V));
        if (!a)
            die("out of memory");
        o->items = a;
        size_t delta = (cap - o->capacity) * sizeof(V);
        used += delta;
        o->bytes += delta;
        o->capacity = cap;
    }
    o->items[o->len++] = v;
    return num(0);
}
static V p_set(V x, V i, V v) {
    node_access(x, true);
    p_at(x, i);
    x.o->items[i.n] = v;
    return num(0);
}
// A fixed vector shares the lifetime of its owner. No realloc or separate
// free is permitted, including for the empty environment of a named function.
static Object *fixed_object(size_t n) {
    if (n > (SIZE_MAX - sizeof(Object)) / sizeof(V))
        die("object too large");
    Object *o = alloc_obj(n * sizeof(V));
    o->textlen = 0;
    o->fixed = true;
    o->items = (V *)(void *)o->data;
    o->len = o->capacity = n;
    return o;
}
static V closure(Code code, size_t n, V *items) {
    Object *o = fixed_object(n);
    o->code = code;
    if (n)
        memcpy(o->items, items, n * sizeof(V));
    return ref(o);
}
static V p_cons(V head, V tail) {
    Object *o = alloc_obj(0);
    V v = ref(o);
    v.n = (int64_t)((uint64_t)tail.n + 1);
    o->head = head.n;
    o->label = tail;  // The only outgoing edge, already scanned by p_gc.
    return v;
}
static V p_car(V v) {
    if (!v.o)
        die("car of empty list");
    return num(v.o->head);
}
static V p_cdr(V v) {
    if (!v.o)
        die("cdr of empty list");
    return v.o->label;
}
static V p_endp(V v) { return num(!v.o); }
static V p_length(V v) { return num(v.n); }
static V p_showlist(V v) {
    putchar('(');
    while (v.o) {
        printf("%" PRId64, p_car(v).n);
        v = p_cdr(v);
        if (v.o)
            putchar(' ');
    }
    puts(")");
    return num(0);
}
static V p_bytes(V s) { return num(s.o ? s.o->textlen : strlen(str(s))); }
static V p_byte(V s, V i) {
    if ((uint64_t)i.n >= (uint64_t)p_bytes(s).n)
        die("byte index out of range");
    return num((unsigned char)str(s)[i.n]);
}
static V p_slice(V s, V lo, V hi) {
    if (lo.n < 0 || hi.n < lo.n || (uint64_t)hi.n > (uint64_t)p_bytes(s).n)
        die("invalid slice");
    size_t n = hi.n - lo.n;
    Object *o = alloc_obj(n + 1);
    memcpy(o->data, str(s) + lo.n, n);
    return ref(o);
}
static V p_cat(V a, V b) {
    size_t n = strlen(str(a)), m = strlen(str(b));
    if (n > SIZE_MAX - m - 1)
        die("string too large");
    Object *o = alloc_obj(n + m + 1);
    memcpy(o->data, str(a), n);
    memcpy(o->data + n, str(b), m);
    return ref(o);
}
// Compiler-only service. The seed can be aliased. Every subsequent
// accumulator is private to this fold and stays rooted across allocation.
static V p_append(V a, V b, V i, V lo) {
    size_t n = p_bytes(a).n, m = p_bytes(b).n;
    const size_t limit = INT64_MAX - sizeof(Object) - 1;
    if (n > limit || m > limit - n)
        die("string too large");
    size_t len = n + m;
    Object *o = a.o;
    if (i.n == lo.n || !o || len >= o->bytes - sizeof(Object)) {
        size_t cap = len < 64 ? 64 : len > limit / 2 ? len : 2 * len;
        o = alloc_obj(cap + 1);
        memcpy(o->data, str(a), n);
    }
    memcpy(o->data + n, str(b), m);
    o->data[len] = 0;
    o->textlen = len;
    return ref(o);
}
static V p_join(V x, V sep) {
    Object *o = node_access(x, false);
    size_t k = strlen(str(sep)), n = 0;
    for (size_t i = 0; i < o->len; i++) {
        size_t len = strlen(str(p_tag(o->items[i])));
        if (k > SIZE_MAX - n - 1 || len > SIZE_MAX - n - k - 1)
            die("string too large");
        n += len + (i ? k : 0);
    }
    Object *out = alloc_obj(n + 1);
    char *p = out->data;
    for (size_t i = 0; i < o->len; i++) {
        if (i) {
            memcpy(p, str(sep), k);
            p += k;
        }
        const char *s = str(p_tag(o->items[i]));
        size_t len = strlen(s);
        memcpy(p, s, len);
        p += len;
    }
    return ref(out);
}
static V p_lower(V s) {
    V copy = p_slice(s, num(0), p_bytes(s));
    for (char *p = copy.o->data; *p; p++)
        if (*p >= 'A' && *p <= 'Z')
            *p += 32;
    return copy;
}
static V p_decimal(V a) {
    Object *o = alloc_obj(32);
    snprintf(o->data, 32, "%" PRId64, a.n);
    o->textlen = strlen(o->data);
    return ref(o);
}
static bool parse(const char *s, int64_t *out) {
    const char *p = s + (*s == '-' || *s == '+');
    if (*p < '0' || *p > '9')
        return false;
    errno = 0;
    char *end;
    intmax_t n = strtoimax(s, &end, 10);
    if (*end || errno || n < INT64_MIN || n > INT64_MAX)
        return false;
    *out = n;
    return true;
}
static V p_numeric(V s) {
    int64_t i;
    return num(parse(str(s), &i));
}
static V p_integer(V s) {
    int64_t i;
    if (!parse(str(s), &i))
        die("expected i64");
    return num(i);
}
static V p_streq(V a, V b) { return num(!strcmp(str(a), str(b))); }
static V p_eq(V a, V b) { return num(a.n == b.n); }
static V p_lt(V a, V b) { return num(a.n < b.n); }
static V p_le(V a, V b) { return num(a.n <= b.n); }
static V p_gt(V a, V b) { return num(a.n > b.n); }
static V p_ge(V a, V b) { return num(a.n >= b.n); }
static V p_not(V a) { return num(!a.n); }
static V p_add(V a, V b) { return num((uint64_t)a.n + b.n); }
static V p_sub(V a, V b) { return num((uint64_t)a.n - b.n); }
static V p_mul(V a, V b) { return num((uint64_t)a.n * b.n); }
static V p_div(V a, V b) {
    if (!b.n)
        die("division by zero");
    return b.n == -1 ? p_sub(num(0), a) : num(a.n / b.n);
}
static V p_rem(V a, V b) {
    if (!b.n)
        die("remainder by zero");
    return num(b.n == -1 ? 0 : a.n % b.n);
}
static V p_band(V a, V b) { return num(a.n & b.n); }
static V p_bor(V a, V b) { return num(a.n | b.n); }
static V p_xor(V a, V b) { return num(a.n ^ b.n); }
static V p_shl(V a, V b) { return num((uint64_t)a.n << (b.n & 63)); }
static V p_shr(V a, V b) { return num(a.n >> (b.n & 63)); }
static V p_print(V x) {
    puts(str(x));
    return num(0);
}
static V p_write(V x) {
    fputs(str(x), stdout);
    return num(0);
}
static V p_showint(V x) {
    printf("%" PRId64 "\n", x.n);
    return num(0);
}
static V p_showbool(V x) {
    puts(x.n ? "true" : "false");
    return num(0);
}
static V p_shownode(V x) {
    printf("#<node %s>\n", str(p_tag(x)));
    return num(0);
}
static V p_showfn(V x) {
    puts("#<closure>");
    return num(0);
}
static V p_showunit(V x) {
    puts("()");
    return num(0);
}
static V p_assert(V x) {
    if (!x.n)
        die("assertion failed");
    return num(0);
}
static V p_argc(void) { return num(nargs); }
static V p_arg(V i) {
    if ((uint64_t)i.n >= (unsigned)nargs)
        die("missing argument");
    return lit(args[i.n]);
}
static V p_argint(V i) { return p_integer(p_arg(i)); }
static V p_argor(V i, V fallback) {
    int64_t n;
    return (uint64_t)i.n < (unsigned)nargs && parse(args[i.n], &n) ? num(n) : fallback;
}
static V p_read(V path) {
    publish_stdout();
    FILE *f = !strcmp(str(path), "-") ? stdin : fopen(str(path), "rb");
    if (!f)
        die("cannot open input");
    size_t n = 0, cap = 4096;
    char *s = (char *)malloc(cap);
    if (!s)
        die("out of memory");
    for (;;) {
        size_t count = fread(s + n, 1, cap - n, f);
        if (memchr(s + n, 0, count))
            die("NUL in input");
        n += count;
        if (n < cap)
            break;
        if (cap > SIZE_MAX / 2)
            die("input too large");
        cap *= 2;
        s = (char *)realloc(s, cap);
        if (!s)
            die("out of memory");
    }
    if (ferror(f))
        die("read failed");
    if (f != stdin)
        fclose(f);
    Object *o = alloc_obj(n + 1);
    memcpy(o->data, s, n);
    free(s);
    return ref(o);
}

#ifdef _WIN32
#include "lispect-windows.h"
#else
// The only external compiler operation accepts already generated C, never Lisp.
// Use argv directly so neither source paths nor output names enter a shell.
static int wait_for(pid_t child) {
    if (child < 0)
        die("cannot fork");
    int status;
    while (waitpid(child, &status, 0) < 0)
        if (errno != EINTR)
            die("cannot wait");
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}

// Text subprocesses use separate anonymous files so large input and output
// cannot block each other. No shell expansion. An empty path reuses argv[0].
static V read_stream(FILE *f) {
    if (fseek(f, 0, SEEK_END)) die("cannot seek output");
    long len = ftell(f);
    if (len < 0 || fseek(f, 0, SEEK_SET)) die("cannot read output");
    Object *o = alloc_obj((size_t)len + 1);
    if (fread(o->data, 1, len, f) != (size_t)len || memchr(o->data, 0, len))
        die("expected text output");
    return ref(o);
}
static V p_process(V command, V input) {
    FILE *in = tmpfile(), *out = tmpfile(), *err = tmpfile();
    if (!in || !out || !err || fputs(str(input), in) < 0 || fseek(in, 0, SEEK_SET))
        die("cannot stage process");
    char **av = (char **)calloc(command.o->len + 3, sizeof *av);
    if (!av) die("out of memory");
    const char *name = str(p_tag(command));
    size_t start = 0;
#ifdef LISPECT_ROSETTA_VM
    // Empty names re-enter the runner, even for non-executable guest files.
    if (!*name) av[start++] = args[-2];
#endif
    av[start++] = *name ? (char *)name : args[-1];
    for (size_t i = 0; i < command.o->len; ++i)
        av[i + start] = (char *)str(p_tag(command.o->items[i]));
    publish_stdout();
    pid_t pid = fork();
    if (!pid) {
        if (dup2(fileno(in), 0) < 0 || dup2(fileno(out), 1) < 0 || dup2(fileno(err), 2) < 0)
            _exit(126);
        fclose(in);
        fclose(out);
        fclose(err);
        execvp(av[0], av);
        _exit(127);
    }
    free(av);
    int status = wait_for(pid);
    fclose(in);
    V *s = enter(2);
    s[0] = p_decimal(num(status));
    s[1] = p_node(s[0]);
    s[0] = read_stream(out);
    p_push(s[1], p_node(s[0]));
    s[0] = read_stream(err);
    p_push(s[1], p_node(s[0]));
    fclose(out);
    fclose(err);
    return leave(s, s[1]);
}

static V p_console(V operation, V data) {
    const char *op = str(operation);
    publish_stdout();
    if (!strcmp(op, "stderr")) {
        fputs(str(data), stderr);
        return lit("");
    }
    if (!strcmp(op, "runtime")) {
        const char *dir = getenv("LISPECT_RUNTIME_DIR");
        return lit(dir ? dir : "compiler");
    }
    // Match the native report transport. This capability is only
    // available through the existing effect-checked console primitive.
    if (!strcmp(op, "file-kind")) {
        struct stat info;
        if (lstat(str(data), &info))
            return lit(errno == ENOENT || errno == ENOTDIR ? "" : "error");
        return lit(S_ISDIR(info.st_mode) ? "directory" :
                   S_ISREG(info.st_mode) ? "file" : S_ISLNK(info.st_mode) ? "link" : "other");
    }
    if (!strcmp(op, "realpath")) {
        char *path = realpath(str(data), NULL);
        if (!path) return lit("");
        size_t len = strlen(path);
        Object *o = alloc_obj(len + 1);
        memcpy(o->data, path, len + 1);
        free(path);
        return ref(o);
    }
    if (!strcmp(op, "write-text-new")) {
        const char *path = str(data), *split = strchr(path, '\n');
        char dest[PATH_MAX];
        if (!split || split == path || (size_t)(split-path) >= sizeof dest)
            die("missing output path");
        memcpy(dest, path, (size_t)(split-path));
        dest[split-path] = 0;
        FILE *file = fopen(dest, "wbx");
        if (!file) die("cannot create output file");
        size_t length = strlen(split+1);
        bool ok = fwrite(split+1, 1, length, file) == length;
        if (fclose(file) || !ok) {
            unlink(dest);
            die("output write failed");
        }
        return p_decimal(num((int64_t)length));
    }
    if (!strcmp(op, "tty")) return lit(isatty(0) && isatty(1) ? "yes" : "");
    if (!strcmp(op, "line")) {
        char *line = NULL;
        size_t cap = 0;
        ssize_t n = getline(&line, &cap, stdin);
        if (n < 0) { free(line); return lit(""); }
        if (memchr(line, 0, n)) die("NUL in input");
        Object *o = alloc_obj(n + 1);
        memcpy(o->data, line, n);
        free(line);
        return ref(o);
    }
    if (!strcmp(op, "key")) {
        struct termios saved, raw;
        if (tcgetattr(0, &saved)) die("cannot read terminal mode");
        raw = saved;
        raw.c_lflag &= ~(ICANON | ECHO | ISIG | IEXTEN);
        raw.c_iflag &= ~(IXON | ICRNL);
        raw.c_cc[VMIN] = 1;
        raw.c_cc[VTIME] = 0;
        if (tcsetattr(0, TCSANOW, &raw)) die("cannot set terminal mode");
        unsigned char byte;
        ssize_t n = read(0, &byte, 1);
        if (tcsetattr(0, TCSANOW, &saved)) die("cannot restore terminal mode");
        if (n < 1 || !byte) return lit("");
        Object *o = alloc_obj(2);
        o->data[0] = byte;
        return ref(o);
    }
    if (!strcmp(op, "escape")) return lit("\033");
    if (!strcmp(op, "load-history") || !strcmp(op, "save-history")) {
        char path[PATH_MAX];
        const char *home = getenv("HOME");
        if (!home || !*home || snprintf(path, sizeof path, "%s/.lispect_history", home) >= (int)sizeof path)
            return lit("");
        if (!strcmp(op, "load-history")) {
            FILE *f = fopen(path, "r");
            if (!f) return lit("");
            V text = read_stream(f);
            fclose(f);
            return text;
        }
        char tmp[PATH_MAX];
        if (snprintf(tmp, sizeof tmp, "%s.XXXXXX", path) >= (int)sizeof tmp) return lit("");
        int fd = mkstemp(tmp);
        if (fd < 0) return lit("");
        FILE *f = fdopen(fd, "w");
        if (!f) { close(fd); unlink(tmp); return lit(""); }
        bool ok = fputs(str(data), f) >= 0;
        if (fclose(f) || !ok || rename(tmp, path)) unlink(tmp);
        return lit("");
    }
    die("unknown console operation");
}

// Transport only. The Lispect verifier owns the SMT script and checks answers.
// Separate anonymous files avoid pipe deadlocks even for large generated proofs.
static V solver_request(V input, bool optional) {
    FILE *in = tmpfile(), *out = tmpfile();
    if (!in || !out || fputs(str(input), in) < 0 || fflush(in) || fseek(in, 0, SEEK_SET))
        die("E_SOLVER: cannot stage solver request");
    publish_stdout();
    pid_t pid = fork();
    if (!pid) {
        if (dup2(fileno(in), STDIN_FILENO) < 0 || dup2(fileno(out), STDOUT_FILENO) < 0)
            _exit(126);
        execlp("z3", "z3", "-in", "-smt2", (char *)0);
        _exit(127);
    }
    bool failed = wait_for(pid) || fseek(out, 0, SEEK_END);
    long len = failed ? -1 : ftell(out);
    if (len <= 0 || fseek(out, 0, SEEK_SET)) {
        fclose(in);
        fclose(out);
        if (optional) return lit("unknown\n");
        die("E_SOLVER: Z3 unavailable or failed");
    }
    Object *answer = alloc_obj((size_t)len + 1);
    if (fread(answer->data, 1, len, out) != (size_t)len) die("E_SOLVER: short response");
    fclose(in);
    fclose(out);
    return ref(answer);
}

#endif
static V p_z3(V input) { return solver_request(input, false); }
static V p_probe(V input) { return solver_request(input, true); }

// Total scalar instruction. The interval pass proves that the clamp is idle.
static V p_root20(V x) {
    int32_t n = x.n < 0 ? 0 : x.n > 1048575 ? 1048575 : (int32_t)x.n;
    int32_t r = 0;
    for (int32_t bit = 512; bit; bit >>= 1) {
        int32_t t = r + bit;
        r = t * t <= n ? t : r;
    }
    return num(r);
}

// Workers access only a private numeric frame and immutable scalar captures.
// All decisions about eligibility, partitioning, identity and merging are in Lisp.
#ifdef LISPECT_PARALLEL
// This ABI is confined to proof-authorized interval workers. The index,
// parameters, partial counts and every live temporary fit a signed word.
typedef struct { int32_t n; } W;
static W w_num(int64_t x) {return (W){(int32_t)x};}
static W w_add(W a,W b) {return w_num((uint32_t)a.n+(uint32_t)b.n);}
static W w_mul(W a,W b) {return w_num((uint32_t)a.n*(uint32_t)b.n);}
static W w_sub(W a,W b) {return w_num((uint32_t)a.n-(uint32_t)b.n);}
static W w_band(W a,W b) {return w_num(a.n & b.n);}
static W w_shr(W a,W b) {return w_num((uint32_t)a.n >> (b.n & 31));}
static W w_shl(W a,W b) {return w_num((uint32_t)a.n << (b.n & 31));}
static W w_lt(W a,W b) {return w_num(a.n < b.n);}
static W w_le(W a,W b) {return w_num(a.n <= b.n);}
static W w_gt(W a,W b) {return w_num(a.n > b.n);}
static W w_ge(W a,W b) {return w_num(a.n >= b.n);}
static W w_not(W a) {return w_num(!a.n);}
static W w_root20(W a) {
#if defined(__aarch64__) && defined(__clang__)
    // All inputs 0..2^20-1 are exactly representable. Even at the top
    // of this range adjacent integral radicands are more than 1/2048
    // apart after sqrt, whereas a binary32 ulp is at most 1/8192.
    return w_num((int32_t)__builtin_sqrtf((float)a.n));
#else
    return w_num(p_root20(num(a.n)).n);
#endif
}
// The value-only frame cannot contain references or participate in GC.
static void w_clear(W *s, size_t n) { (void)s; (void)n; }


#include <pthread.h>
typedef struct {
    int64_t lo, hi, value;
    const V *env;
    pthread_t thread;
    bool started;
} Task;
static void dispatch(void *(*worker)(void *), Task *tasks, unsigned count) {
    for (unsigned j=0; j<count; ++j) {
        Task *task = &tasks[j];
        task->started = j+1<count && !pthread_create(&task->thread, NULL, worker, task);
        if (!task->started) worker(task);
    }
    for (unsigned j=0; j<count; ++j)
        if (tasks[j].started && pthread_join(tasks[j].thread, NULL)) die("joining worker failed");
}
#endif

#ifdef LISPECT_SHARED
#include <pthread.h>
typedef int (*LpRange)(const unsigned char *const *, size_t, size_t, uint64_t *);
typedef struct {
    LpRange range;
    const unsigned char *const *buffers;
    size_t lo, hi;
    uint64_t value;
    int status;
    pthread_t thread;
    bool started;
} LpChunk;

static void *lp_sum_worker(void *arg) {
    LpChunk *c = arg;
    c->status = c->range(c->buffers, c->lo, c->hi, &c->value);
    return NULL;
}

static int lp_sum_ranges(LpRange range, const unsigned char *const *buffers,
                         size_t n, uint64_t *out, unsigned jobs) {
    if (n < 65536 || jobs == 1) return range(buffers, 0, n, out);
    LpChunk chunks[64];
    size_t lo = 0;
    for (unsigned i = 0; i < jobs; ++i) {
        size_t hi = lo + n / jobs + (i < n % jobs);
        LpChunk *c = &chunks[i];
        *c = (LpChunk){.range=range, .buffers=buffers, .lo=lo, .hi=hi};
        c->started = i+1 < jobs && !pthread_create(&c->thread, NULL, lp_sum_worker, c);
        if (!c->started) lp_sum_worker(c);
        lo = hi;
    }
    uint64_t total = 0;
    int status = 0;
    for (unsigned i = 0; i < jobs; ++i) {
        LpChunk *c = &chunks[i];
        if (c->started) pthread_join(c->thread, NULL);
        status |= c->status;
        total += c->value;
    }
    if (!status) *out = total;
    return status;
}
#endif

// Native compilation services are optional. Other hosts decline the
// optimization and use the ordinary checked, serial lowering.
#ifdef LISPECT_ARM64_IMAGE
static V p_assemble(V src, V path, V dest, V rules, V visitor);
#else
static V p_assemble(V src, V path, V dest, V rules, V visitor) { return num(0); }
#endif
#ifdef LISPECT_ROSETTA_VM
static V p_step(V op, V x, V y);
#else
static V p_step(V op, V x, V y) { die("native-step outside lowering"); }
#endif

static V p_isarm(void) {
#ifdef LISPECT_ARM64_IMAGE
    return num(1);
#else
    return num(0);
#endif
}

#define ARM64_MARK "// lispect-arm64-v1\n"
#ifdef LISPECT_ARM64_IMAGE
static bool arm64_image(const char *source, const char *dest);
#endif
#ifndef _WIN32
static bool build(const char *source, const char *dest) {
    char tmp[PATH_MAX], cfile[PATH_MAX], exe[PATH_MAX];
    if (snprintf(tmp, sizeof tmp, "%s.tmp.XXXXXX", dest) >= (int)sizeof(tmp) - 16 ||
        !mkdtemp(tmp))
        die("cannot stage output");
    snprintf(cfile, sizeof cfile, "%s/main.c", tmp);
    snprintf(exe, sizeof exe, "%s/app", tmp);
    bool arm = !strncmp(source, ARM64_MARK, sizeof(ARM64_MARK) - 1);
#ifdef LISPECT_ARM64_IMAGE
    if (arm) {
        bool saved = arm64_image(source, exe) && !rename(exe, dest);
        unlink(exe);
        rmdir(tmp);
        return saved;
    }
#endif
    FILE *f = fopen(cfile, "w");
    if (!f) {
        rmdir(tmp);
        return false;
    }
    bool ok = fputs(source, f) >= 0;
    if (fclose(f))
        ok = false;
    if (ok) {
        publish_stdout();
        pid_t pid = fork();
        if (pid == 0) {
            if (arm) {
                const char *rt = getenv("LISPECT_ARM64_RUNTIME");
                execl(rt ? rt : "target/selfhost/arm64-runtime", "arm64-runtime", cfile, exe, (char *)0);
                _exit(127);
            }
            const char *dir = getenv("LISPECT_RUNTIME_DIR");
            if (!strncmp(source, "#define LISPECT_SHARED\n", sizeof("#define LISPECT_SHARED\n") - 1)) {
                execlp("clang", "clang", "-std=c11", "-O3", "-march=native", "-shared",
                       "-fPIC", "-pthread", "-I", dir ? dir : "compiler", "-o", exe, cfile, (char *)0);
                _exit(127);
            }
            if (!strncmp(source, "// lispect-metal\n", 17)) {
                execlp("clang++", "clang++", "-x", "objective-c++", "-std=c++17",
                       "-fobjc-arc", "-O3", "-march=native", "-framework", "Foundation",
                       "-framework", "Metal", "-I", dir ? dir : "compiler", "-o", exe,
                       cfile, (char *)0);
                _exit(127);
            }
            execlp("clang", "clang", "-std=c11", "-O3", "-march=native", "-pthread", "-I", dir ? dir : "compiler", "-o", exe,
                   cfile, (char *)0);
            _exit(127);
        }
        ok = wait_for(pid) == 0 && !rename(exe, dest);
    }
    unlink(cfile);
    unlink(exe);
    rmdir(tmp);
    return ok;
}
static V p_build(V code, V src, V out) {
    struct stat a, b;
    if (!stat(str(src), &a) && !stat(str(out), &b) && a.st_dev == b.st_dev &&
        a.st_ino == b.st_ino)
        die("output would overwrite source");
    if (!build(str(code), str(out)))
        die("E_BUILD: native build failed");
    return num(0);
}
static V p_run(V code, V skip) {
    if (skip.n < 0 || skip.n > nargs)
        die("invalid argument offset");
    char tmp[] = "/tmp/lispect-run.XXXXXX";
    if (!mkdtemp(tmp))
        die("cannot stage executable");
    char exe[128];
    snprintf(exe, sizeof exe, "%s/app", tmp);
    if (!build(str(code), exe)) {
        rmdir(tmp);
        die("E_BUILD: native build failed");
    }
    publish_stdout();
    pid_t pid = fork();
    if (pid == 0) {
        char **av = args + skip.n - 1;
        av[0] = exe;
        execv(exe, av);
        _exit(127);
    }
    int status = wait_for(pid);
    unlink(exe);
    rmdir(tmp);
    if (status)
        exit(status);
    return num(0);
}
#endif
#if !defined(LISPECT_SHARED) && !defined(LISPECT_ARM64_IMAGE)
static V entry(V, V *);
#if defined(_WIN32) && defined(UNICODE)
int wmain(int argc, wchar_t **wide) {
    if (!setlocale(LC_CTYPE, ".UTF-8")) die("UTF-8 runtime required");
    char **argv = calloc((size_t)argc + 1, sizeof *argv);
    if (!argv) die("out of memory");
    for (int i = 0; i < argc; ++i) {
        size_t n = wcstombs(NULL, wide[i], 0);
        if (n == (size_t)-1) die("invalid argument encoding");
        argv[i] = malloc(n + 1);
        if (!argv[i]) die("out of memory");
        if (wcstombs(argv[i], wide[i], n + 1) != n) die("invalid argument");
    }
#else
int main(int argc, char **argv) {
#endif
#ifdef _WIN32
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    _setmode(_fileno(stderr), _O_BINARY);
#endif
    nargs = argc - 1;
    args = argv + 1;
    entry(num(0), NULL);
    publish_stdout();
    p_gc();
    return 0;
}

#endif
#endif
