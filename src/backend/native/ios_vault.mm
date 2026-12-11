// Called off the Qt UI thread for operations that can show a system prompt.
#import <Foundation/Foundation.h>
#import <LocalAuthentication/LocalAuthentication.h>
#import <Security/Security.h>
#include <cstring>

extern "C" __attribute__((used, visibility("default")))
int pf_vault_key(int operation, const char *account, unsigned char *key)
{
    @autoreleasepool {
        if (operation == 0) {
            LAContext *context = [[LAContext alloc] init];
            return [context canEvaluatePolicy:LAPolicyDeviceOwnerAuthenticationWithBiometrics error:nullptr] ? 1 : 0;
        }
        NSString *name = [NSString stringWithUTF8String:account];
        NSMutableDictionary *query = [@{(__bridge id)kSecClass: (__bridge id)kSecClassGenericPassword,
            (__bridge id)kSecAttrService: @"to.pornfetch.account-vault.v1",
            (__bridge id)kSecAttrAccount: name,
            (__bridge id)kSecAttrSynchronizable: @NO} mutableCopy];
        if (operation == 3) {
            OSStatus status = SecItemDelete((__bridge CFDictionaryRef)query);
            return status == errSecSuccess || status == errSecItemNotFound;
        }
        if (operation == 1) {
            SecAccessControlRef access = SecAccessControlCreateWithFlags(NULL,
                kSecAttrAccessibleWhenPasscodeSetThisDeviceOnly, kSecAccessControlBiometryCurrentSet, NULL);
            if (!access) return 0;
            NSMutableDictionary *attributes = [query mutableCopy];
            attributes[(__bridge id)kSecAttrAccessControl] = (__bridge id)access;
            attributes[(__bridge id)kSecValueData] = [NSData dataWithBytes:key length:32];
            OSStatus status = SecItemAdd((__bridge CFDictionaryRef)attributes, NULL);
            CFRelease(access);
            if (status != errSecSuccess) return 0;
        } else if (operation != 2) return 0;
        query[(__bridge id)kSecReturnData] = @YES;
        query[(__bridge id)kSecUseOperationPrompt] = @"Porn Fetch";
        CFTypeRef found = NULL;
        OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)query, &found);
        bool ok = status == errSecSuccess && found && CFGetTypeID(found) == CFDataGetTypeID()
            && CFDataGetLength((CFDataRef)found) == 32;
        if (ok) memcpy(key, CFDataGetBytePtr((CFDataRef)found), 32);
        if (found) CFRelease(found);
        if (!ok && operation == 1) {
            [query removeObjectForKey:(__bridge id)kSecReturnData];
            [query removeObjectForKey:(__bridge id)kSecUseOperationPrompt];
            SecItemDelete((__bridge CFDictionaryRef)query);
        }
        return ok;
    }
}
