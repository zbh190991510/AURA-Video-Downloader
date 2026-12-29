# Keep youtubedl-android and Jackson models intact
-keep class com.yausername.** { *; }
-keep class com.fasterxml.jackson.** { *; }
-dontwarn com.fasterxml.jackson.**
-dontwarn org.apache.commons.io.**
-dontwarn okhttp3.**
-dontwarn okio.**
