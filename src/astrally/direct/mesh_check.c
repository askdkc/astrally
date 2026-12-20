// Loaded with PyDLL, so the GIL stays held while inspecting decoded JSON.
// This fast path can only accept a complete scan. Any other result returns
// to the original Python checks, which retain their exception order.
#include <Python.h>
#include <stdint.h>
#include <string.h>

static int bounded_integer(PyObject *obj, int64_t limit, int64_t *value) {
    if (!PyLong_CheckExact(obj)) return 0;
    int overflow = 0;
    *value = PyLong_AsLongLongAndOverflow(obj, &overflow);
    int64_t ok;
    return !overflow && !lispect_call_valid_index(*value,limit,&ok) && ok;
}

static int number(PyObject *obj) {
    double v;
    if (PyFloat_CheckExact(obj)) v = PyFloat_AS_DOUBLE(obj);
    else if (PyLong_CheckExact(obj)) {
        int overflow = 0;
        v = (double)PyLong_AsLongLongAndOverflow(obj, &overflow);
        if (overflow) return 0;
    } else return 0;
    int64_t bits, ok;
    memcpy(&bits,&v,sizeof(bits));
    return !lispect_call_coordinate(bits,&ok) && ok;
}

// Width zero denotes polygon faces. For fixed-width rows limit=0 means
// coordinates and limit=256 means strictly integral colour or optical bytes.
int mesh_rows(PyObject *rows, int width, int limit) {
    if (!PyList_CheckExact(rows)) return -1;
    Py_ssize_t n = PyList_GET_SIZE(rows);
    if (n > 1200000 || width < 0 || width > 4) return -1;
    int corners = 0;
    for (Py_ssize_t j = 0; j < n; ++j) {
        PyObject *row = PyList_GET_ITEM(rows, j);
        if (!PyList_CheckExact(row)) return -1;
        Py_ssize_t m = PyList_GET_SIZE(row);
        int64_t ok, values[8];
        if (width) {
            if (m != width) return -1;
        } else if (lispect_call_face_size(m,&ok) || !ok || m > 8) return -1;
        for (int k = 0; k < m; ++k) {
            PyObject *item = PyList_GET_ITEM(row,k);
            if (!limit) {
                if (!number(item)) return -1;
            } else {
                if (!bounded_integer(item,limit,&values[k])) return -1;
                if (!width) for (int i = 0; i < k; ++i)
                    if (values[i] == values[k]) return -1;
            }
        }
        corners += (int)m;
    }
    return corners;
}

// Only built-in containers are handled here. Never coerce user-defined
// numeric objects. The caller discards partial results on fallback.
static int sequence(PyObject *a) {
    return PyList_CheckExact(a) || PyTuple_CheckExact(a);
}

static int append_row(PyObject *rows, PyObject *row) {
    if (!row) return -1;
    int status = PyList_Append(rows, row);
    Py_DECREF(row);
    return status;
}

int mesh_fans(PyObject *faces, int limit, PyObject *out) {
    if (!sequence(faces) || !PyList_CheckExact(out) || out == faces) return 0;
    for (Py_ssize_t i = 0; i < PySequence_Fast_GET_SIZE(faces); ++i) {
        PyObject *f = PySequence_Fast_GET_ITEM(faces,i);
        if (!sequence(f)) return 0;
        Py_ssize_t n = PySequence_Fast_GET_SIZE(f);
        if (n < 3 || n > 1000000) return 0;
        for (Py_ssize_t j = 0; j < n; ++j) {
            int64_t index;
            if (!bounded_integer(PySequence_Fast_GET_ITEM(f,j),limit,&index)) return 0;
        }
        for (Py_ssize_t j = 0; j < n-2; ++j) {
            PyObject *row = PyList_New(3);
            if (!row) return -1;
            for (int lane = 0; lane < 3; ++lane) {
                int64_t k;
                if (lispect_call_fan_corner(j,lane,&k) || k < 0 || k >= n) {
                    Py_DECREF(row);
                    return 0;
                }
                PyList_SET_ITEM(row,lane,Py_NewRef(PySequence_Fast_GET_ITEM(f,k)));
            }
            if (append_row(out,row)) return -1;
        }
    }
    return PyList_GET_SIZE(out) > 0;
}

static int band(PyObject *faces, int first, int last, int n, int tuples) {
    for (int i = 0; i < n; ++i) {
        int64_t j;
        lispect_call_next_ring_index(i,n,&j);
        PyObject *face = Py_BuildValue(tuples ? "(iiii)" : "[iiii]",
            first+i, first+(int)j, last+(int)j, last+i);
        if (append_row(faces,face)) return -1;
    }
    return 0;
}

int mesh_band(PyObject *faces, int first, int last, int n) {
    if (!PyList_CheckExact(faces) || n < 3 || n > 1000000 ||
        first < 0 || last < 0 || first > INT32_MAX-n || last > INT32_MAX-n) return 0;
    return band(faces,first,last,n,1) ? -1 : 1;
}

static int cap(PyObject *faces, int start, int n, int reverse) {
    PyObject *row = PyList_New(n);
    if (!row) return -1;
    for (int i = 0; i < n; ++i) {
        PyObject *v = PyLong_FromLong(start + (reverse ? n-1-i : i));
        if (!v) { Py_DECREF(row); return -1; }
        PyList_SET_ITEM(row,i,v);
    }
    return append_row(faces,row);
}

int mesh_loft(PyObject *vertices, PyObject *faces, PyObject *rings) {
    if (!PyList_CheckExact(vertices) || !PyList_CheckExact(faces) || !sequence(rings) ||
        vertices == faces || rings == vertices || rings == faces) return 0;
    Py_ssize_t count = PySequence_Fast_GET_SIZE(rings), start = PyList_GET_SIZE(vertices);
    if (count < 2 || count > 1000000 || start > INT32_MAX) return 0;
    Py_ssize_t n = 0;
    // Preflight every ring before touching either destination.
    for (Py_ssize_t i = 0; i < count; ++i) {
        PyObject *ring = PySequence_Fast_GET_ITEM(rings,i);
        if (!sequence(ring) || ring == faces || ring == vertices) return 0;
        if (!i) n = PySequence_Fast_GET_SIZE(ring);
        if (n < 3 || n > (INT32_MAX-start)/count || PySequence_Fast_GET_SIZE(ring) != n) return 0;
        for (int j = 0; j < n; ++j)
            if (!sequence(PySequence_Fast_GET_ITEM(ring,j))) return 0;
    }
    if (cap(faces,start,n,1)) return -1;
    for (int i = 0; i < count; ++i) {
        PyObject *ring = PySequence_Fast_GET_ITEM(rings,i);
        for (int j = 0; j < n; ++j) {
            PyObject *p = PySequence_Fast_GET_ITEM(ring,j);
            if (append_row(vertices,PySequence_List(p))) return -1;
        }
        if (i && band(faces,start+(i-1)*n,start+i*n,n,0)) return -1;
    }
    return cap(faces,start+(count-1)*n,n,0) ? -1 : 1;
}
