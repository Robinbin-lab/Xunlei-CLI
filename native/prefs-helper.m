#import <Foundation/Foundation.h>
#import <CoreFoundation/CoreFoundation.h>
static CFStringRef app=CFSTR("com.xunlei.Thunder");
static NSArray *keys(void) { return @[@"silentCreatingBTTask",@"LastSavePath"]; }
static NSDictionary *snapshot(void) {
 NSMutableDictionary *r=[NSMutableDictionary dictionary];
 for(NSString *key in keys()) {
  id v=CFBridgingRelease(CFPreferencesCopyValue((__bridge CFStringRef)key,app,kCFPreferencesCurrentUser,kCFPreferencesAnyHost));
  r[key]=v?@{@"present":@YES,@"value":v}:@{@"present":@NO};
 }
 return r;
}
int main(int argc,const char **argv) { @autoreleasepool {
 if(argc!=2) return 2;
 NSString *mode=@(argv[1]);
 if([mode isEqual:@"read"]) {
  CFPreferencesSynchronize(app,kCFPreferencesCurrentUser,kCFPreferencesAnyHost);
  NSData *d=[NSJSONSerialization dataWithJSONObject:snapshot() options:NSJSONWritingPrettyPrinted error:nil];
  puts([[NSString alloc] initWithData:d encoding:NSUTF8StringEncoding].UTF8String);return 0;
 }
 if([mode isEqual:@"restore-last"]) {
  NSData *input=[[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
  NSDictionary *args=[NSJSONSerialization JSONObjectWithData:input options:0 error:nil];
  if(![args isKindOfClass:NSDictionary.class]) return 2;
  id expected=args[@"expected"], prior=args[@"original"];
  if(![expected isKindOfClass:NSString.class] || ![expected hasPrefix:@"/"] ||
     (prior!=NSNull.null && ![prior isKindOfClass:NSString.class])) return 2;
  if(!CFPreferencesSynchronize(app,kCFPreferencesCurrentUser,kCFPreferencesAnyHost) ||
     ![snapshot()[@"LastSavePath"][@"value"] isEqual:expected]) return 3;
  CFPreferencesSetValue(CFSTR("LastSavePath"),prior==NSNull.null?NULL:(__bridge CFPropertyListRef)prior,
                        app,kCFPreferencesCurrentUser,kCFPreferencesAnyHost);
  return CFPreferencesSynchronize(app,kCFPreferencesCurrentUser,kCFPreferencesAnyHost)?0:3;
 }
 if(![mode isEqual:@"write"]) return 2;
 NSData *d=[[NSFileHandle fileHandleWithStandardInput] readDataToEndOfFile];
 NSDictionary *values=[NSJSONSerialization JSONObjectWithData:d options:0 error:nil];
 if(![values isKindOfClass:NSDictionary.class] || values.count!=2) return 2;
 for(NSString *k in keys()) {
  NSDictionary *entry=values[k]; if(![entry isKindOfClass:NSDictionary.class] || !entry[@"present"])return 2;
  id v=entry[@"value"];
  if([entry[@"present"] boolValue] && (!v || !([k isEqual:@"LastSavePath"]?[v isKindOfClass:NSString.class]:CFGetTypeID((__bridge CFTypeRef)v)==CFBooleanGetTypeID())))return 2;
 }
 for(NSString *k in keys()) {
  NSDictionary *entry=values[k];
  CFPreferencesSetValue((__bridge CFStringRef)k,[entry[@"present"] boolValue]?(__bridge CFPropertyListRef)entry[@"value"]:NULL,app,kCFPreferencesCurrentUser,kCFPreferencesAnyHost);
 }
 return CFPreferencesSynchronize(app,kCFPreferencesCurrentUser,kCFPreferencesAnyHost)?0:3;
}}
