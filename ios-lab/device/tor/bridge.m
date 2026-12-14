// One Tor instance per app process. The worker never calls back into Python.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <pthread.h>
#include <unistd.h>
#include "tor_api.h"
#ifdef __APPLE__
#import <Foundation/Foundation.h>
#endif

static char torrc[PATH_MAX];
static char *args[] = {
    "tor", "-f", torrc, "--DataDirectory", NULL, "--quiet",
    "--ClientOnly", "1", "--SafeLogging", "1", "--SafeSocks", "1",
    "--AvoidDiskWrites", "1", "--__DisableSignalHandlers", "1",
    "--SocksPort", "0", "--ControlPort", "0", "--DisableNetwork", "1",
    "--Log", "err stderr", NULL
};

static void *run_tor(void *config)
{
    tor_run_main(config);
    tor_main_configuration_free(config);
    free(args[4]);
    return NULL;
}

static PyObject *start(PyObject *self, PyObject *arg)
{
    static int started = 0;
    if (started) {
        PyErr_SetString(PyExc_RuntimeError, "Tor already started in this process");
        return NULL;
    }
    const char *path;
    if (!PyArg_Parse(arg, "s", &path)) return NULL;
#ifdef __APPLE__
    @autoreleasepool {
        NSURL *url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:path] isDirectory:YES];
        if (![url setResourceValue:@YES forKey:NSURLIsExcludedFromBackupKey error:NULL]) {
            PyErr_SetString(PyExc_OSError, "Cannot exclude Tor state from backups");
            return NULL;
        }
    }
#endif
    if (snprintf(torrc, sizeof(torrc), "%s/torrc", path) >= (int)sizeof(torrc)) {
        PyErr_SetString(PyExc_ValueError, "Tor directory path is too long");
        return NULL;
    }
    tor_main_configuration_t *cfg = tor_main_configuration_new();
    if (!cfg) return PyErr_NoMemory();
    args[4] = strdup(path);
    int fd = -1;
    if (args[4] && tor_main_configuration_set_command_line(cfg,
            (int)(sizeof(args) / sizeof(*args)) - 1, args) == 0) {
        // Tor owns the other end of this pre-authenticated Unix socket pair.
        fd = tor_main_configuration_setup_control_socket(cfg);
    }
    pthread_t thread;
    if (fd < 0 || pthread_create(&thread, NULL, run_tor, cfg)) {
        if (fd >= 0) close(fd);
        tor_main_configuration_free(cfg);
        free(args[4]);
        PyErr_SetString(PyExc_OSError, "Cannot start embedded Tor");
        return NULL;
    }
    started = 1;
    pthread_detach(thread);
    PyObject *result = PyLong_FromLong(fd);
    if (!result) close(fd);
    return result;
}

static PyMethodDef methods[] = {
    {"start", start, METH_O, "Start Tor offline and return its private control socket descriptor."},
    {NULL}
};

static struct PyModuleDef module = {
    PyModuleDef_HEAD_INIT, "_ios_tor", NULL, -1, methods
};

PyMODINIT_FUNC PyInit__ios_tor(void)
{
    PyObject *m = PyModule_Create(&module);
    if (m && PyModule_AddStringConstant(m, "version", tor_api_get_provider_version()) < 0) {
        Py_DECREF(m);
        return NULL;
    }
    return m;
}
