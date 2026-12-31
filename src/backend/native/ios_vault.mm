// Included by the ARC-enabled Objective-C++ entry point. Prompting calls run on a worker.
#import <Foundation/Foundation.h>
#import <LocalAuthentication/LocalAuthentication.h>
#import <Security/Security.h>
#include <QtCore/QCoreApplication>
#include <QtCore/QString>
#include <cstring>

#if !__has_feature(objc_arc)
#error "The iOS account vault requires ARC"
#endif

// Keep in sync with src/shared/session_vault/mobile.py. Only 1 means success.
enum VaultResult {
    VaultSuccess = 1, VaultUnavailable = 0, VaultCancelled = -1, VaultLocked = -2,
    VaultMissing = -3, VaultRejected = -4, VaultFailure = -5
};

static int vaultAvailability(LAContext *context)
{
    NSError *error = nil;
    if ([context canEvaluatePolicy:LAPolicyDeviceOwnerAuthenticationWithBiometrics error:&error])
        return VaultSuccess;
    return error.code == LAErrorBiometryLockout ? VaultLocked : VaultUnavailable;
}

static int vaultStatus(OSStatus status, LAContext *context)
{
    switch (status) {
        case errSecSuccess: return VaultSuccess;
        case errSecUserCanceled: return VaultCancelled;
        case errSecItemNotFound: return VaultMissing;
        case errSecInteractionNotAllowed:
        case errSecNotAvailable: return VaultUnavailable;
        case errSecAuthFailed:
            // Biometry can become locked while the prompt is on screen.
            return vaultAvailability(context) == VaultLocked ? VaultLocked : VaultRejected;
        default: return VaultFailure;
    }
}

extern "C" __attribute__((used, visibility("default")))
int pf_vault_key(int operation, const char *account, unsigned char *key)
{
    @autoreleasepool {
        if (operation == 0) return vaultAvailability([LAContext new]);
        if (!account || !*account || operation < 1 || operation > 3) return VaultFailure;
        NSString *name = [NSString stringWithUTF8String:account];
        if (!name) return VaultFailure;
        NSDictionary *identity = @{
            (__bridge id)kSecClass: (__bridge id)kSecClassGenericPassword,
            (__bridge id)kSecAttrService: @"to.pornfetch.account-vault.v1",
            (__bridge id)kSecAttrAccount: name,
            (__bridge id)kSecAttrSynchronizable: @NO
        };
        if (operation == 3) {
            // Forgetting never requires an unlock or a successful availability probe.
            OSStatus status = SecItemDelete((__bridge CFDictionaryRef)identity);
            return status == errSecSuccess || status == errSecItemNotFound ? VaultSuccess : VaultFailure;
        }
        if (!key) return VaultFailure;
        LAContext *context = [LAContext new];
        int availability = vaultAvailability(context);
        if (availability != VaultSuccess) return availability;
        context.localizedReason = QCoreApplication::translate(
            "AccountVault", operation == 1 ? "Save session" : "Unlock account").toNSString();
        if (operation == 1) {
            SecAccessControlRef access = SecAccessControlCreateWithFlags(NULL,
                kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, kSecAccessControlBiometryCurrentSet, NULL);
            if (!access) return VaultFailure;
            NSMutableDictionary *attributes = [identity mutableCopy];
            attributes[(__bridge id)kSecAttrAccessControl] = CFBridgingRelease(access);
            attributes[(__bridge id)kSecValueData] = [NSData dataWithBytes:key length:32];
            OSStatus status = SecItemAdd((__bridge CFDictionaryRef)attributes, NULL);
            if (status != errSecSuccess) return vaultStatus(status, context);
        }

        NSMutableDictionary *query = [identity mutableCopy];
        query[(__bridge id)kSecReturnData] = @YES;
        query[(__bridge id)kSecUseAuthenticationContext] = context;
        CFTypeRef found = NULL;
        OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)query, &found);
        NSData *value = CFBridgingRelease(found);
        if (status == errSecSuccess && [value isKindOfClass:[NSData class]] && value.length == 32
                && (operation != 1 || memcmp(key, value.bytes, 32) == 0)) {
            memcpy(key, value.bytes, 32);
            return VaultSuccess;
        }
        if (operation == 1) {
            OSStatus cleanup = SecItemDelete((__bridge CFDictionaryRef)identity);
            if (cleanup != errSecSuccess && cleanup != errSecItemNotFound)
                NSLog(@"Account key cleanup failed (%d)", (int)cleanup);
        }
        return status == errSecSuccess ? VaultFailure : vaultStatus(status, context);
    }
}
