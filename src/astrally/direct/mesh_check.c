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
