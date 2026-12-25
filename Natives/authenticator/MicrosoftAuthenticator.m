#import "AFNetworking.h"
#import "BaseAuthenticator.h"
#import "../ios_uikit_bridge.h"
#import "../utils.h"
#include "jni.h"

typedef void(^XSTSCallback)(NSString *xsts, NSString *uhs);

// Any step of the sign-in can answer with an empty body, an error page or JSON without the field we
// need. Checking the type here keeps that from raising an exception in the middle of the sign-in.
static NSString *stringOrNil(id object) {
    return [object isKindOfClass:NSString.class] && [object length] > 0 ? object : nil;
}

static id valueForKey(id object, NSString *key) {
    return [object isKindOfClass:NSDictionary.class] ? object[key] : nil;
}

static id firstObjectOf(id object) {
    return [object isKindOfClass:NSArray.class] ? [object firstObject] : nil;
}

static NSString *unexpectedResponse(NSString *step) {
    NSLog(@"[MSA] Unexpected response at step: %@", step);
    return [NSString stringWithFormat:localize(@"login.msa.error.response", nil), localize(step, nil)];
}

@implementation MicrosoftAuthenticator

- (void)acquireAccessToken:(NSString *)authcode refresh:(BOOL)refresh callback:(Callback)callback {
    callback(localize(@"login.msa.progress.acquireAccessToken", nil), YES);

    if (!stringOrNil(authcode)) {
        callback(unexpectedResponse(@"login.msa.progress.acquireAccessToken"), NO);
        return;
    }

    NSDictionary *data = @{
        @"client_id": @"00000000402b5328",
        (refresh ? @"refresh_token" : @"code"): authcode,
        @"grant_type": refresh ? @"refresh_token" : @"authorization_code",
        @"redirect_url": @"https://login.live.com/oauth20_desktop.srf",
        @"scope": @"service::user.auth.xboxlive.com::MBI_SSL"
    };

    AFHTTPSessionManager *manager = AFHTTPSessionManager.manager;
    [manager GET:@"https://login.live.com/oauth20_token.srf" parameters:data headers:nil progress:nil success:^(NSURLSessionDataTask *task, NSDictionary *response) {
        NSString *accessToken = stringOrNil(valueForKey(response, @"access_token"));
        NSString *refreshToken = stringOrNil(valueForKey(response, @"refresh_token"));
        if (!accessToken || !refreshToken) {
            callback(unexpectedResponse(@"login.msa.progress.acquireAccessToken"), NO);
            return;
        }
        self.authData[@"msaRefreshToken"] = refreshToken;
        [self acquireXBLToken:accessToken callback:callback];
    } failure:^(NSURLSessionDataTask *task, NSError *error) {
        if (refresh && [error.domain isEqualToString:NSURLErrorDomain] &&
          (error.code == NSURLErrorDataNotAllowed || error.code == NSURLErrorNotConnectedToInternet)) {
            // The account token is expired and offline
            self.authData[@"accessToken"] = @"offline";
            callback(nil, YES);
        } else {
            callback(error, NO);
        }
    }];
}

- (void)acquireXBLToken:(NSString *)accessToken callback:(Callback)callback {
    callback(localize(@"login.msa.progress.acquireXBLToken", nil), YES);

    NSDictionary *data = @{
        @"Properties": @{
            @"AuthMethod": @"RPS",
            @"SiteName": @"user.auth.xboxlive.com",
            @"RpsTicket": accessToken
        },
        @"RelyingParty": @"http://auth.xboxlive.com",
        @"TokenType": @"JWT"
    };

    AFHTTPSessionManager *manager = AFHTTPSessionManager.manager;
    manager.requestSerializer = AFJSONRequestSerializer.serializer;
    [manager POST:@"https://user.auth.xboxlive.com/user/authenticate" parameters:data headers:nil progress:nil success:^(NSURLSessionDataTask *task, NSDictionary *response) {
        NSString *xblToken = stringOrNil(valueForKey(response, @"Token"));
        if (!xblToken) {
            callback(unexpectedResponse(@"login.msa.progress.acquireXBLToken"), NO);
            return;
        }

        Callback innerCallback = ^(id status, BOOL success) {
            if (!success) {
                callback(status, NO);
                return;
            } else if (status) {
                return;
            }
            // Obtain XSTS for authenticating to Minecraft
            [self acquireXSTSFor:@"rp://api.minecraftservices.com/" token:xblToken xstsCallback:^(NSString *xsts, NSString *uhs){
                self.authData[@"xuid"] = uhs;
                [self acquireMinecraftToken:uhs xstsToken:xsts callback:callback];
            } callback:callback];
        };

        // Obtain XSTS for getting the Xbox gamertag
        [self acquireXSTSFor:@"http://xboxlive.com" token:xblToken xstsCallback:^(NSString *xsts, NSString *uhs){
            [self acquireXboxProfile:uhs xstsToken:xsts callback:innerCallback];
        } callback:callback];
    } failure:^(NSURLSessionDataTask *task, NSError *error) {
        callback(error, NO);
    }];
}

- (void)acquireXSTSFor:(NSString *)replyingParty token:(NSString *)xblToken xstsCallback:(XSTSCallback)xstsCallback callback:(Callback)callback {
    callback(localize(@"login.msa.progress.acquireXSTS", nil), YES);

    NSDictionary *data = @{
       @"Properties": @{
           @"SandboxId": @"RETAIL",
           @"UserTokens": @[
               xblToken
           ]
       },
       @"RelyingParty": replyingParty,
       @"TokenType": @"JWT",
    };

    AFHTTPSessionManager *manager = AFHTTPSessionManager.manager;
    manager.requestSerializer = AFJSONRequestSerializer.serializer;
    [manager POST:@"https://xsts.auth.xboxlive.com/xsts/authorize" parameters:data headers:nil progress:nil success:^(NSURLSessionDataTask *task, NSDictionary *response) {
        NSDictionary *claims = valueForKey(response, @"DisplayClaims");
        NSString *uhs = stringOrNil(valueForKey(firstObjectOf(valueForKey(claims, @"xui")), @"uhs"));
        NSString *xsts = stringOrNil(valueForKey(response, @"Token"));
        if (!uhs || !xsts) {
            callback(unexpectedResponse(@"login.msa.progress.acquireXSTS"), NO);
            return;
        }
        xstsCallback(xsts, uhs);
    } failure:^(NSURLSessionDataTask *task, NSError *error) {
        NSString *errorString;
        NSData *errorData = error.userInfo[AFNetworkingOperationFailingURLResponseDataErrorKey];
        id errorDict = errorData.length > 0 ? [NSJSONSerialization JSONObjectWithData:errorData options:kNilOptions error:nil] : nil;
        NSNumber *xerr = valueForKey(errorDict, @"XErr");
        NSLog(@"[MSA] XSTS failed: %@, XErr: %@", error.localizedDescription, xerr);
        if (![xerr isKindOfClass:NSNumber.class]) {
            // Not an answer about the account, for example a timeout or a server error
            callback(error, NO);
            return;
        }
        switch (xerr.longLongValue - 2148916230ll) {
            case 3:
                errorString = @"login.msa.error.xsts.noxboxacc";
                break;
            case 5:
                errorString = @"login.msa.error.xsts.noxbox";
                break;
            case 6:
            case 7:
                errorString = @"login.msa.error.xsts.krverify";
                break;
            case 8:
                errorString = @"login.msa.error.xsts.underage";
                break;
            default:
                callback([NSString stringWithFormat:localize(@"login.msa.error.xsts.unknown", nil), xerr], NO);
                return;
        }
        callback(localize(errorString, nil), NO);
    }];
}


- (void)acquireXboxProfile:(NSString *)xblUhs xstsToken:(NSString *)xblXsts callback:(Callback)callback {
    callback(localize(@"login.msa.progress.acquireXboxProfile", nil), YES);

    NSDictionary *headers = @{
        @"x-xbl-contract-version": @"2",
        @"Authorization": [NSString stringWithFormat:@"XBL3.0 x=%@;%@", xblUhs, xblXsts]
    };

    AFHTTPSessionManager *manager = AFHTTPSessionManager.manager;
    [manager GET:@"https://profile.xboxlive.com/users/me/profile/settings?settings=PublicGamerpic,Gamertag" parameters:nil headers:headers progress:nil success:^(NSURLSessionDataTask *task, NSDictionary *response) {
        NSArray *settings = valueForKey(firstObjectOf(valueForKey(response, @"profileUsers")), @"settings");
        for (id setting in [settings isKindOfClass:NSArray.class] ? settings : @[]) {
            NSString *settingId = stringOrNil(valueForKey(setting, @"id"));
            NSString *value = stringOrNil(valueForKey(setting, @"value"));
            if (!value) continue;
            if ([settingId isEqualToString:@"PublicGamerpic"]) {
                self.authData[@"profilePicURL"] = [NSString stringWithFormat:@"%@&h=120&w=120", value];
            } else if ([settingId isEqualToString:@"Gamertag"]) {
                self.authData[@"xboxGamertag"] = value;
            }
        }
        if (!self.authData[@"xboxGamertag"]) {
            callback(unexpectedResponse(@"login.msa.progress.acquireXboxProfile"), NO);
            return;
        }
        callback(nil, YES);
    } failure:^(NSURLSessionDataTask *task, NSError *error) {
        callback(error, NO);
    }];
}

- (void)acquireMinecraftToken:(NSString *)xblUhs xstsToken:(NSString *)xblXsts callback:(Callback)callback {
    callback(localize(@"login.msa.progress.acquireMCToken", nil), YES);

    NSDictionary *data = @{
        @"identityToken": [NSString stringWithFormat:@"XBL3.0 x=%@;%@", xblUhs, xblXsts]
    };

    AFHTTPSessionManager *manager = AFHTTPSessionManager.manager;
    manager.requestSerializer = AFJSONRequestSerializer.serializer;
    [manager POST:@"https://api.minecraftservices.com/authentication/login_with_xbox" parameters:data headers:nil progress:nil success:^(NSURLSessionDataTask *task, NSDictionary *response) {
        NSString *accessToken = stringOrNil(valueForKey(response, @"access_token"));
        if (!accessToken) {
            callback(unexpectedResponse(@"login.msa.progress.acquireMCToken"), NO);
            return;
        }
        self.authData[@"accessToken"] = accessToken;
        [self checkMCProfile:accessToken callback:callback];
    } failure:^(NSURLSessionDataTask *task, NSError *error) {
        callback(error, NO);
    }];
}

- (void)checkMCProfile:(NSString *)mcAccessToken callback:(Callback)callback {
    self.authData[@"expiresAt"] = @((long)[NSDate.date timeIntervalSince1970] + 86400);

    callback(localize(@"login.msa.progress.checkMCProfile", nil), YES);

    NSDictionary *headers = @{
        @"Authorization": [NSString stringWithFormat:@"Bearer %@", mcAccessToken]
    };
    AFHTTPSessionManager *manager = AFHTTPSessionManager.manager;
    manager.requestSerializer = AFJSONRequestSerializer.serializer;
    [manager GET:@"https://api.minecraftservices.com/minecraft/profile" parameters:nil headers:headers progress:nil success:^(NSURLSessionDataTask *task, NSDictionary *response) {
        NSString *uuid = stringOrNil(valueForKey(response, @"id"));
        NSString *name = stringOrNil(valueForKey(response, @"name"));
        if (uuid.length != 32 || !name) {
            callback(unexpectedResponse(@"login.msa.progress.checkMCProfile"), NO);
            return;
        }
        self.authData[@"profileId"] = [NSString stringWithFormat:@"%@-%@-%@-%@-%@",
            [uuid substringWithRange:NSMakeRange(0, 8)],
            [uuid substringWithRange:NSMakeRange(8, 4)],
            [uuid substringWithRange:NSMakeRange(12, 4)],
            [uuid substringWithRange:NSMakeRange(16, 4)],
            [uuid substringWithRange:NSMakeRange(20, 12)]
        ];
        self.authData[@"profilePicURL"] = [NSString stringWithFormat:@"https://mc-heads.net/head/%@/120", self.authData[@"profileId"]];
        self.authData[@"oldusername"] = self.authData[@"username"];
        self.authData[@"username"] = name;
        callback(nil, [self saveChanges]);
    } failure:^(NSURLSessionDataTask *task, NSError *error) {
        NSData *errorData = error.userInfo[AFNetworkingOperationFailingURLResponseDataErrorKey];
        id errorDict = errorData.length > 0 ? [NSJSONSerialization JSONObjectWithData:errorData options:kNilOptions error:nil] : nil;
        if ([stringOrNil(valueForKey(errorDict, @"error")) isEqualToString:@"NOT_FOUND"]) {
            // If there is no profile, use the Xbox gamertag as username with Demo mode
            self.authData[@"profileId"] = @"00000000-0000-0000-0000-000000000000";
            self.authData[@"username"] = [NSString stringWithFormat:@"Demo.%@", self.authData[@"xboxGamertag"]];

            if ([self saveChanges]) {
                callback(@"DEMO", YES);
                callback(nil, YES);
            } else {
                callback(nil, NO);
            }
            return;
        }

        callback(error, NO);
    }];
}

- (void)loginWithCallback:(Callback)callback {
    [self acquireAccessToken:self.authData[@"input"] refresh:NO callback:callback];
}

- (void)refreshTokenWithCallback:(Callback)callback {
    // Move tokens to keychain if we haven't
    if (!self.tokenData) {
        showDialog(localize(@"Error", nil), @"Failed to load account tokens from keychain");
        callback(nil, YES);
        return;
    }

    if ([NSDate.date timeIntervalSince1970] > [self.authData[@"expiresAt"] longValue]) {
        [self acquireAccessToken:self.tokenData[@"refreshToken"] refresh:YES callback:callback];
    } else {
        callback(nil, YES);
    }
}

- (BOOL)saveChanges {
    BOOL savedToKeychain = [self setAccessToken:self.authData[@"accessToken"] refreshToken:self.authData[@"msaRefreshToken"]];
    if (!savedToKeychain) {
        showDialog(localize(@"Error", nil), @"Failed to save account tokens to keychain");
        return NO;
    }
    [self.authData removeObjectsForKeys:@[@"accessToken", @"msaRefreshToken"]];
    return [super saveChanges];
}

#pragma mark Keychain

+ (NSDictionary *)keychainQueryForKey:(NSString *)profile extraInfo:(NSDictionary *)extra {
    NSMutableDictionary *dict = @{
        (id)kSecClass: (id)kSecClassGenericPassword,
        (id)kSecAttrService: @"AccountToken",
        (id)kSecAttrAccount: profile,
    }.mutableCopy;
    if (extra) {
        [dict addEntriesFromDictionary:extra];
    }
    return dict;
}

+ (NSDictionary *)tokenDataOfProfile:(NSString *)profile {
    if (!stringOrNil(profile)) {
        return nil;
    }
    NSDictionary *dict = [MicrosoftAuthenticator keychainQueryForKey:profile extraInfo:@{
        (id)kSecMatchLimit: (id)kSecMatchLimitOne,
        (id)kSecReturnData: (id)kCFBooleanTrue
    }];
    CFTypeRef resultData = nil;
    OSStatus status = SecItemCopyMatching((__bridge CFDictionaryRef)dict, &resultData);
    if (status == errSecSuccess) {
        NSError *error = nil;
        NSSet *classes = [NSSet setWithObjects:NSDictionary.class, NSString.class, nil];
        NSDictionary *result = [NSKeyedUnarchiver unarchivedObjectOfClasses:classes fromData:(__bridge_transfer NSData *)resultData error:&error];
        if (error) {
            NSDebugLog(@"[MicrosoftAuthenticator] Failed to unarchive token data: %@", error);
        }
        return result;
    } else {
        return nil;
    }
}

+ (void)clearTokenDataOfProfile:(NSString *)profile {
    if (!stringOrNil(profile)) {
        return;
    }
    NSDictionary *dict = [MicrosoftAuthenticator keychainQueryForKey:profile extraInfo:nil];
    SecItemDelete((__bridge CFDictionaryRef)dict);
}

- (BOOL)setAccessToken:(NSString *)accessToken refreshToken:(NSString *)refreshToken {
    NSString *xuid = stringOrNil(self.authData[@"xuid"]);
    if (!accessToken || !refreshToken || !xuid) {
        NSDebugLog(@"[MicrosoftAuthenticator] BUG: nil accessToken:%d, refreshToken:%d, xuid:%d", !accessToken, !refreshToken, !xuid);
        return NO;
    }
    NSData *data = [NSKeyedArchiver archivedDataWithRootObject:@{
        @"accessToken": accessToken,
        @"refreshToken": refreshToken,
    } requiringSecureCoding:YES error:nil];
    NSDictionary *dict = [MicrosoftAuthenticator keychainQueryForKey:xuid extraInfo:@{
        (id)kSecAttrAccessible: (id)kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
        (id)kSecValueData: data
    }];
    SecItemDelete((__bridge CFDictionaryRef)dict);
    OSStatus status = SecItemAdd((__bridge CFDictionaryRef)dict, NULL);
    return status == errSecSuccess;
}

- (NSDictionary *)tokenData {
    return [MicrosoftAuthenticator tokenDataOfProfile:self.authData[@"xuid"]];
}

@end
