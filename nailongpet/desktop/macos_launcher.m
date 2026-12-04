#import <Cocoa/Cocoa.h>
#import <errno.h>
#import <stdio.h>

static NSString *LauncherLogPath(void) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSURL *support = [[fm URLsForDirectory:NSApplicationSupportDirectory
                                 inDomains:NSUserDomainMask] firstObject];
    NSURL *dir = [support URLByAppendingPathComponent:@"NailongPet" isDirectory:YES];
    [fm createDirectoryAtURL:dir withIntermediateDirectories:YES attributes:nil error:nil];
    return [[dir URLByAppendingPathComponent:@"launcher.log"] path];
}

static void AppendLog(NSString *message) {
    NSString *path = LauncherLogPath();
    NSData *data = [[message stringByAppendingString:@"\n"]
                    dataUsingEncoding:NSUTF8StringEncoding];
    NSFileManager *fm = [NSFileManager defaultManager];
    if (![fm fileExistsAtPath:path]) {
        [data writeToFile:path atomically:YES];
        return;
    }
    NSFileHandle *handle = [NSFileHandle fileHandleForWritingAtPath:path];
    [handle seekToEndOfFile];
    [handle writeData:data];
    [handle closeFile];
}

static void ShowFailure(NSString *message) {
    [NSApplication sharedApplication];
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = @"奶龙启动失败";
    alert.informativeText = message;
    [alert addButtonWithTitle:@"好"];
    [alert runModal];
}

static NSString *ReadablePython(NSString *root) {
    NSFileManager *fm = [NSFileManager defaultManager];
    NSString *override = [[[NSProcessInfo processInfo] environment] objectForKey:@"PYTHON"];
    if (override.length > 0 && [fm isExecutableFileAtPath:override]) {
        return override;
    }
    NSString *venv = [root stringByAppendingPathComponent:@"nailongpet/.venv/bin/python"];
    if ([fm isExecutableFileAtPath:venv]) {
        return venv;
    }
    if ([fm isExecutableFileAtPath:@"/usr/bin/python3"]) {
        return @"/usr/bin/python3";
    }
    if ([fm isExecutableFileAtPath:@"/opt/homebrew/bin/python3"]) {
        return @"/opt/homebrew/bin/python3";
    }
    return nil;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        NSURL *appURL = [[NSBundle mainBundle] bundleURL];
        NSString *root = [[appURL URLByDeletingLastPathComponent] path];
        NSString *launchPy = [root stringByAppendingPathComponent:@"nailongpet/launch.py"];
        AppendLog([NSString stringWithFormat:@"===== 原生启动器（APP_ROOT=%@）=====", root]);

        if (![[NSFileManager defaultManager] fileExistsAtPath:launchPy]) {
            NSString *message = [NSString stringWithFormat:
                @"找不到奶龙项目文件。请把本 App 放回项目根目录后再打开。\n日志：%@",
                LauncherLogPath()];
            AppendLog(message);
            ShowFailure(message);
            return 1;
        }

        // Native launchd apps need this explicit read to trigger the macOS
        // Files-and-Folders consent prompt for projects stored on Desktop.
        FILE *probe = fopen([launchPy fileSystemRepresentation], "r");
        if (probe == NULL) {
            NSString *message = [NSString stringWithFormat:
                @"macOS 没有允许奶龙读取桌面项目（%s）。\n"
                 "请到“系统设置 > 隐私与安全性 > 文件与文件夹”允许“奶龙桌宠”。\n日志：%@",
                strerror(errno), LauncherLogPath()];
            AppendLog(message);
            ShowFailure(message);
            return 1;
        }
        fclose(probe);

        NSString *python = ReadablePython(root);
        if (python == nil) {
            NSString *message = [NSString stringWithFormat:
                @"找不到可运行 launch.py 的 Python 3。\n请安装 Python 3.12 后重试。\n日志：%@",
                LauncherLogPath()];
            AppendLog(message);
            ShowFailure(message);
            return 1;
        }

        NSTask *task = [[NSTask alloc] init];
        NSMutableArray<NSString *> *args = [NSMutableArray arrayWithObject:launchPy];
        for (int i = 1; i < argc; i++) {
            [args addObject:[NSString stringWithUTF8String:argv[i]]];
        }
        task.launchPath = python;
        task.arguments = args;
        task.currentDirectoryPath = root;
        AppendLog([NSString stringWithFormat:@"调用 launch.py：%@ %@", python, launchPy]);

        NSFileHandle *handle = [NSFileHandle fileHandleForWritingAtPath:LauncherLogPath()];
        [handle seekToEndOfFile];
        task.standardOutput = handle;
        task.standardError = handle;
        @try {
            [task launch];
            [task waitUntilExit];
        } @catch (NSException *exc) {
            AppendLog([NSString stringWithFormat:@"原生启动器异常：%@", exc.reason]);
            ShowFailure([NSString stringWithFormat:@"启动进程失败：%@\n日志：%@",
                         exc.reason, LauncherLogPath()]);
            return 1;
        }
        [handle closeFile];
        if (task.terminationStatus != 0) {
            NSString *message = [NSString stringWithFormat:
                @"桌宠启动失败。\n日志：~/Library/Application Support/NailongPet/nailongpet.log"];
            AppendLog([NSString stringWithFormat:@"launch.py 返回 %d。", task.terminationStatus]);
            ShowFailure(message);
            return (int)task.terminationStatus;
        }
        AppendLog(@"launch.py 执行成功。");
    }
    return 0;
}
