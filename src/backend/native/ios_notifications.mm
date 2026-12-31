// Included by the generated iOS entry point. All command state belongs to the main queue.
#import <Foundation/Foundation.h>
#import <UIKit/UIKit.h>
#import <UserNotifications/UserNotifications.h>
#import <dispatch/dispatch.h>
#include <QtCore/QFileSystemWatcher>
#include <QtCore/QTimer>
#include <QtCore/QVariant>
#include <QtGui/QGuiApplication>

static NSString *notificationDirectory()
{
    NSString *cache = NSSearchPathForDirectoriesInDomains(NSCachesDirectory, NSUserDomainMask, YES).firstObject;
    return [cache stringByAppendingPathComponent:@"PornFetchNotifications"];
}

static NSString *notificationState(UNNotificationSettings *settings)
{
    if (settings.authorizationStatus == UNAuthorizationStatusNotDetermined) return @"pending";
    if (settings.authorizationStatus == UNAuthorizationStatusProvisional) return @"quiet";
    if (settings.authorizationStatus != UNAuthorizationStatusAuthorized) return @"denied";
    if (settings.alertSetting == UNNotificationSettingEnabled
            || settings.lockScreenSetting == UNNotificationSettingEnabled) return @"allowed";
    return settings.notificationCenterSetting == UNNotificationSettingEnabled ? @"quiet" : @"denied";
}

static bool notificationCommandActive = false;
static NSData *lastNotificationCommand = nil;

static void consumeNotificationCommand()
{
    @autoreleasepool {
        if (notificationCommandActive || !QCoreApplication::instance()) return;
        NSString *session = QCoreApplication::instance()->property("pfNotificationSession").toString().toNSString();
        if (!session.length) return; // The Python controller has not started yet.
        NSString *path = [notificationDirectory() stringByAppendingPathComponent:@"notifications-request.json"];
        NSError *readError = nil;
        NSData *data = [NSData dataWithContentsOfFile:path options:0 error:&readError];
        if (!data) {
            if (readError.code != NSFileReadNoSuchFileError)
                NSLog(@"Notification request read failed (%ld)", (long)readError.code);
            return;
        }
        NSDictionary *command = [NSJSONSerialization JSONObjectWithData:data options:0 error:nullptr];
        bool valid = [command isKindOfClass:[NSDictionary class]]
            && [session isEqual:command[@"session"]] && [command[@"id"] isKindOfClass:[NSString class]]
            && [command[@"action"] isKindOfClass:[NSString class]];
        // If a previous unlink failed, retry only the acknowledgment.
        if (!valid || [lastNotificationCommand isEqual:data]) {
            NSError *error = nil;
            if (![[NSFileManager defaultManager] removeItemAtPath:path error:&error])
                NSLog(@"Notification request cleanup failed (%ld)", (long)error.code);
            return;
        }
        notificationCommandActive = true;
        UNUserNotificationCenter *center = [UNUserNotificationCenter currentNotificationCenter];
        // Acknowledge only after the final result has been written.
        void (^publish)(NSString *) = ^(NSString *state) {
            dispatch_async(dispatch_get_main_queue(), ^{
                notificationCommandActive = false;
                // Cache eviction or a new controller can replace an in-flight request.
                if (![data isEqual:[NSData dataWithContentsOfFile:path]]) {
                    consumeNotificationCommand();
                    return;
                }
                lastNotificationCommand = data;
                NSDictionary *result = @{@"state": state, @"session": session, @"id": command[@"id"]};
                NSError *error = nil;
                NSData *json = [NSJSONSerialization dataWithJSONObject:result options:0 error:&error];
                NSString *output = [notificationDirectory() stringByAppendingPathComponent:@"notifications-state.json"];
                if (![json writeToFile:output options:NSDataWritingAtomic error:&error])
                    NSLog(@"Notification status write failed (%ld)", (long)error.code);
                if (![[NSFileManager defaultManager] removeItemAtPath:path error:&error])
                    NSLog(@"Notification acknowledgment failed (%ld)", (long)error.code);
            });
        };
        void (^finish)(BOOL) = ^(BOOL success) {
            if (!success) {
                publish(@"unavailable");
                return;
            }
            [center getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *settings) {
                publish(notificationState(settings));
            }];
        };
        NSString *action = command[@"action"];
        if ([action isEqualToString:@"enable"]) {
            [center getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *settings) {
                if (settings.authorizationStatus != UNAuthorizationStatusNotDetermined) {
                    publish(notificationState(settings));
                    return;
                }
                [center requestAuthorizationWithOptions:UNAuthorizationOptionAlert
                    completionHandler:^(BOOL granted, NSError *error) {
                        if (error) NSLog(@"Notification authorization failed (%ld)", (long)error.code);
                        finish(error == nil);
                    }];
            }];
        } else if ([action isEqualToString:@"settings"]) {
            [[UIApplication sharedApplication] openURL:[NSURL URLWithString:UIApplicationOpenSettingsURLString]
                options:@{} completionHandler:^(BOOL opened) {
                    if (!opened) NSLog(@"Could not open notification settings");
                    finish(opened);
                }];
        } else if ([action isEqualToString:@"disable"]) {
            [center removePendingNotificationRequestsWithIdentifiers:@[@"download-results"]];
            [center removeDeliveredNotificationsWithIdentifiers:@[@"download-results"]];
            finish(YES);
        } else if ([action isEqualToString:@"notify"] && [command[@"message"] isKindOfClass:[NSString class]]
                   && [command[@"title"] isKindOfClass:[NSString class]]) {
            [center getNotificationSettingsWithCompletionHandler:^(UNNotificationSettings *settings) {
                NSString *state = notificationState(settings);
                if (![state isEqual:@"allowed"] && ![state isEqual:@"quiet"]) {
                    publish(state);
                    return;
                }
                UNMutableNotificationContent *content = [UNMutableNotificationContent new];
                content.title = command[@"title"];
                content.body = command[@"message"];
                content.threadIdentifier = @"download-results";
                UNNotificationRequest *request = [UNNotificationRequest requestWithIdentifier:@"download-results"
                    content:content trigger:nil];
                [center addNotificationRequest:request withCompletionHandler:^(NSError *error) {
                    if (error) NSLog(@"Notification scheduling failed (%ld)", (long)error.code);
                    finish(error == nil);
                }];
            }];
        } else {
            finish([action isEqualToString:@"status"]);
        }
    }
}

static void watchNotificationDirectory(QFileSystemWatcher *watcher)
{
    @autoreleasepool {
        NSString *path = notificationDirectory();
        QString directory = QString::fromNSString(path);
        if (!watcher->directories().contains(directory)) {
            NSError *error = nil;
            if (![[NSFileManager defaultManager] createDirectoryAtPath:path
                    withIntermediateDirectories:YES attributes:nil error:&error] || !watcher->addPath(directory)) {
                NSLog(@"Notification watch unavailable (%ld)", (long)error.code);
                return;
            }
        }
        consumeNotificationCommand();
    }
}

static void startNotificationBridge()
{
    auto *watcher = new QFileSystemWatcher(QCoreApplication::instance());
    QObject::connect(watcher, &QFileSystemWatcher::directoryChanged, watcher,
        [watcher](const QString &) { watchNotificationDirectory(watcher); });
    QTimer::singleShot(0, watcher, [watcher] {
        if (auto *app = qobject_cast<QGuiApplication *>(QCoreApplication::instance())) {
            QObject::connect(app, &QGuiApplication::applicationStateChanged, watcher,
                [watcher](Qt::ApplicationState state) {
                    if (state == Qt::ApplicationActive) watchNotificationDirectory(watcher);
                });
        }
        watchNotificationDirectory(watcher);
    });
}
Q_COREAPP_STARTUP_FUNCTION(startNotificationBridge)
