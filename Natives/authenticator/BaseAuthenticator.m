#import <Security/Security.h>
#import "AFNetworking.h"
#import "BaseAuthenticator.h"
#import "../LauncherPreferences.h"
#import "../ios_uikit_bridge.h"
#import "../utils.h"

@implementation BaseAuthenticator

static BaseAuthenticator *current = nil;

+ (id)current {
    if (current == nil) {
        [self loadSavedName:getPrefObject(@"internal.selected_account")];
    }
    return current;
}

+ (void)setCurrent:(BaseAuthenticator *)auth {
    current = auth;
}

+ (id)loadSavedName:(NSString *)name {
    NSMutableDictionary *authData = parseJSONFromFile([NSString stringWithFormat:@"%s/accounts/%@.json", getenv("POJAV_HOME"), name]);
    if (authData[@"NSErrorObject"] != nil) {
        NSError *error = ((NSError *)authData[@"NSErrorObject"]);
        if (error.code != NSFileReadNoSuchFileError) {
            showDialog(localize(@"Error", nil), error.localizedDescription);
        }
        return nil;
    }

    if ([authData[@"expiresAt"] longValue] == 0) {
        return [[LocalAuthenticator alloc] initWithData:authData];
    } else { 
        return [[MicrosoftAuthenticator alloc] initWithData:authData];
    }
}

+ (NSString *)localizedMessageForStatus:(id)status {
    if ([status isKindOfClass:NSString.class] && [status length] > 0) {
        return status;
    }
    if (![status isKindOfClass:NSError.class]) {
        return localize(@"login.msa.error.unknown", nil);
    }

    NSError *error = status;
    NSString *message = error.localizedDescription ?: localize(@"login.msa.error.unknown", nil);

    // The services usually explain in the response body what went wrong. The body can just as well
    // be missing, empty or an HTML page, so only pick known fields out of it.
    NSData *body = error.userInfo[AFNetworkingOperationFailingURLResponseDataErrorKey];
    id json = body.length > 0 ? [NSJSONSerialization JSONObjectWithData:body options:kNilOptions error:nil] : nil;
    if ([json isKindOfClass:NSDictionary.class]) {
        for (NSString *key in @[@"error_description", @"errorMessage", @"Message", @"error"]) {
            NSString *detail = json[key];
            if ([detail isKindOfClass:NSString.class] && detail.length > 0) {
                return [NSString stringWithFormat:@"%@\n\n%@", message, detail];
            }
        }
    }
    return message;
}

- (id)initWithData:(NSMutableDictionary *)data {
    current = self = [self init];
    self.authData = data;
    return self;
}

// A new account only becomes the current one in saveChanges, when it has a name. The launcher shows the name
// of the current one whenever iOS lays out the window, such as when the sheet for a passkey closes in the
// middle of the sign-in, and crashed without one.
- (id)initWithInput:(NSString *)string {
    self = [self init];
    self.authData = [[NSMutableDictionary alloc] init];
    self.authData[@"input"] = string;
    return self;
}

- (void)loginWithCallback:(Callback)callback {
}

- (void)refreshTokenWithCallback:(Callback)callback {
}

- (BOOL)saveChanges {
    NSError *error;

    [self.authData removeObjectForKey:@"input"];

    NSString *newPath = [NSString stringWithFormat:@"%s/accounts/%@.json", getenv("POJAV_HOME"), self.authData[@"username"]];
    if (self.authData[@"oldusername"] != nil && ![self.authData[@"username"] isEqualToString:self.authData[@"oldusername"]]) {
        NSString *oldPath = [NSString stringWithFormat:@"%s/accounts/%@.json", getenv("POJAV_HOME"), self.authData[@"oldusername"]];
        [NSFileManager.defaultManager moveItemAtPath:oldPath toPath:newPath error:&error];
        // handle error?
    }

    [self.authData removeObjectForKey:@"oldusername"];

    error = saveJSONToFile(self.authData, newPath);

    if (error != nil) {
        showDialog(@"Error while saving file", error.localizedDescription);
        return NO;
    }
    current = self;
    return YES;
}

@end
