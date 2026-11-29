allprojects {
    repositories {
        google()
        mavenCentral()
    }
}

// 插件模块（如 flutter_pcm_sound）自带的 compileSdk 是老的 android-33，
// 而它依赖的 androidx 已经要求 34+，会让 checkDebugAarMetadata 失败。
// 必须在任何工程被评估之前挂 afterEvaluate，之后设置会报 "too late to set compileSdk"。
subprojects {
    afterEvaluate {
        val android = extensions.findByName("android")
        if (android is com.android.build.gradle.BaseExtension) {
            android.compileSdkVersion(36)
        }
    }
}

val newBuildDir: Directory = rootProject.layout.buildDirectory.dir("../../build").get()
rootProject.layout.buildDirectory.value(newBuildDir)

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}
subprojects {
    project.evaluationDependsOn(":app")
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}
