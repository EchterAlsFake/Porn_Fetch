#include <jni.h>
#include <stdlib.h>

// Android's native bridge can give translated ARM libraries a different
// environ from the one android.system.Os.setenv updates in the host runtime.
JNIEXPORT void JNICALL
Java_org_kivy_android_PythonActivity_setNativeEnvironment(
        JNIEnv *env, jclass activity, jstring key, jstring value) {
    const char *name = (*env)->GetStringUTFChars(env, key, NULL);
    if (!name) return;
    const char *text = (*env)->GetStringUTFChars(env, value, NULL);
    if (text) {
        setenv(name, text, 1);
        (*env)->ReleaseStringUTFChars(env, value, text);
    }
    (*env)->ReleaseStringUTFChars(env, key, name);
}
