allprojects {
    repositories {
        google()
        mavenCentral()
    }
}

val newBuildDir: Directory =
    rootProject.layout.buildDirectory
        .dir("../../build")
        .get()
rootProject.layout.buildDirectory.value(newBuildDir)

subprojects {
    val newSubprojectBuildDir: Directory = newBuildDir.dir(project.name)
    project.layout.buildDirectory.value(newSubprojectBuildDir)
}
subprojects {
    project.evaluationDependsOn(":app")
}

// The UnifiedPush connector pulls the JVM `tink` artifact while
// flutter_secure_storage pins `tink-android`; both ship the same classes and
// AGP refuses the duplicate in assembleRelease. Keep the Android artifact at
// the connector's version and drop the JVM one.
subprojects {
    configurations.configureEach {
        exclude(group = "com.google.crypto.tink", module = "tink")
        resolutionStrategy {
            force("com.google.crypto.tink:tink-android:1.24.0")
        }
    }
}

tasks.register<Delete>("clean") {
    delete(rootProject.layout.buildDirectory)
}
