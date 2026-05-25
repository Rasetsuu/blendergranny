"""Blender addon entry point for native Granny2 support."""

bl_info = {
    "name": "Granny2 Native (.gr2)",
    "author": "ciupix + Codex",
    "version": (0, 1, 61),
    "blender": (3, 6, 0),
    "location": "File > Import-Export",
    "description": "Import and export Granny2 .gr2 files with native parsers",
    "category": "Import-Export",
}


def _load_bpy():
    try:
        import bpy  # type: ignore
        from bpy_extras.io_utils import ExportHelper, ImportHelper  # type: ignore
        from pathlib import Path
        from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty  # type: ignore
    except Exception:
        return None, None, None, None, None, None, None, None, None
    return bpy, ExportHelper, ImportHelper, Path, BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty


bpy, ExportHelper, ImportHelper, Path, BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty = _load_bpy()


if bpy is not None:

    class IMPORT_SCENE_OT_gr2_native(bpy.types.Operator, ImportHelper):
        bl_idname = "import_scene.gr2_native"
        bl_label = "Import Granny2 (.gr2)"
        bl_options = {"REGISTER", "UNDO"}

        filename_ext = ".gr2"
        filter_glob: StringProperty(default="*.gr2;*.GR2", options={"HIDDEN"})
        import_mode: EnumProperty(
            name="Import Mode",
            description="Choose whether selected file is a model or an animation file",
            items=(
                ("MODEL", "Model / Mesh GR2", "Import meshes, skeletons, and optional paired animation"),
                ("ANIMATION_TO_SELECTED", "Import Animation Only", "Import animation .gr2 as editable action, creating a preview armature when needed"),
            ),
            default="MODEL",
        )
        armature_display_type: EnumProperty(
            name="Armature Style",
            description="Viewport display style for imported GR2 armatures",
            items=(
                ("STICK", "Stick", "Thin stick bones"),
                ("WIRE", "Wire", "Wire bones"),
                ("BBONE", "B-Bone", "Large editable bones"),
                ("ENVELOPE", "Envelope", "Envelope bones"),
                ("OCTAHEDRAL", "Octahedral", "Classic Blender bones"),
            ),
            default="STICK",
        )
        armature_bone_size: FloatProperty(
            name="Bone Display Size",
            description="Scale preview/imported bone display length",
            default=1.0,
            min=0.01,
            max=20.0,
        )
        scale: FloatProperty(
            name="Scale",
            description="Scale imported vertex positions",
            default=1.0,
            min=0.0001,
            max=10000.0,
        )
        max_meshes: IntProperty(
            name="Max Meshes",
            description="Maximum mesh objects to import",
            default=64,
            min=1,
            max=4096,
        )
        import_uvs: BoolProperty(
            name="Import UVs",
            description="Create UV layer when texture coordinates exist",
            default=True,
        )
        flip_uv_v: BoolProperty(
            name="Flip UV V",
            description="Flip texture V coordinates from Granny image space into Blender UV space",
            default=True,
        )
        import_vertices_without_faces: BoolProperty(
            name="Import Vertex-Only Meshes",
            description="Import meshes even when topology indices are absent",
            default=True,
        )
        import_vertex_groups: BoolProperty(
            name="Import Vertex Groups",
            description="Create vertex groups from Granny mesh bone bindings and weights",
            default=True,
        )
        import_armatures: BoolProperty(
            name="Import Armatures",
            description="Create Blender armatures from Granny skeletons",
            default=True,
        )
        import_animations: BoolProperty(
            name="Import Animations",
            description="Create Blender actions from Granny animation metadata",
            default=True,
        )
        shade_smooth: BoolProperty(
            name="Shade Smooth",
            description="Use smooth polygon shading on imported meshes",
            default=True,
        )
        animation_filepath: StringProperty(
            name="Animation GR2",
            description="Optional separate .gr2 animation file to apply to the imported armature",
            default="",
            subtype="FILE_PATH",
        )
        load_textures: BoolProperty(
            name="Load Textures",
            description="Resolve texture file paths and connect image nodes when files exist",
            default=True,
        )
        texture_search_roots: StringProperty(
            name="Texture Search Roots",
            description="Extra texture search roots separated by semicolons",
            default="",
        )

        def draw(self, context):
            layout = self.layout
            layout.prop(self, "import_mode")
            layout.prop(self, "armature_display_type")
            layout.prop(self, "armature_bone_size")
            if self.import_mode == "ANIMATION_TO_SELECTED":
                box = layout.box()
                box.label(text="Select armature to apply action.")
                box.label(text="If none selected, creates preview armature from tracks.")
                return
            layout.prop(self, "scale")
            layout.prop(self, "max_meshes")
            layout.prop(self, "import_uvs")
            layout.prop(self, "flip_uv_v")
            layout.prop(self, "import_vertices_without_faces")
            layout.prop(self, "import_vertex_groups")
            layout.prop(self, "import_armatures")
            layout.prop(self, "import_animations")
            layout.prop(self, "shade_smooth")
            if self.import_animations:
                layout.prop(self, "animation_filepath")
            layout.prop(self, "load_textures")
            layout.prop(self, "texture_search_roots")

        def execute(self, context):
            from .gr2.file import read_gr2
            from .gr2.fixup import load_sections
            from .gr2.geometry import extract_mesh_geometries
            from .gr2.skeleton import extract_skeletons
            from .gr2.animation import extract_animation_set
            from .gr2.decompress import DecompressionError

            gr2_file = read_gr2(self.filepath)
            try:
                loaded = load_sections(gr2_file)
                if self.import_mode == "ANIMATION_TO_SELECTED":
                    animation_set = extract_animation_set(loaded)
                    targets = _selected_armatures(context)
                    if not targets:
                        targets = _create_preview_armatures_from_animation(
                            context,
                            context.collection,
                            animation_set,
                            self.scale,
                            _import_axis_matrix(loaded),
                            self.armature_display_type,
                            self.armature_bone_size,
                        )
                    created = _create_animation_actions(animation_set, targets, context.scene)
                    self.report({"INFO"}, f"Imported {len(targets)} preview rigs, {created} actions from {gr2_file.path.name}")
                    return {"FINISHED"}
                geometries = extract_mesh_geometries(loaded, max_meshes=self.max_meshes)
                skeletons = extract_skeletons(loaded) if self.import_armatures else ()
                animation_loaded = loaded
                if self.import_animations and self.animation_filepath:
                    animation_loaded = load_sections(read_gr2(self.animation_filepath))
                animation_set = extract_animation_set(animation_loaded) if self.import_animations else None
            except DecompressionError as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}

            collection = context.collection
            axis_matrix = _import_axis_matrix(loaded)
            armatures = [
                _create_armature_object(
                    context,
                    collection,
                    skeleton,
                    self.scale,
                    axis_matrix,
                    self.armature_display_type,
                    self.armature_bone_size,
                )
                for skeleton in skeletons
                if skeleton.bones
            ]
            if self.import_animations and animation_set is not None and not armatures:
                selected_armatures = _selected_armatures(context)
                if selected_armatures:
                    armatures = selected_armatures
            if animation_set is not None:
                _create_animation_actions(animation_set, armatures, context.scene)
            texture_roots = _parse_texture_roots(self.texture_search_roots)
            made = 0
            for geometry in geometries:
                if not geometry.triangles and not self.import_vertices_without_faces:
                    continue
                vertices = [
                    tuple(axis_matrix @ _Vector(position) * self.scale)
                    for position in geometry.positions
                ]
                mesh = bpy.data.meshes.new(geometry.name)
                mesh.from_pydata(vertices, [], list(geometry.triangles))
                for material in geometry.materials:
                    mesh.materials.append(
                        _create_blender_material(
                            material,
                            gr2_file.path,
                            texture_roots,
                            load_textures=self.load_textures,
                        )
                    )
                for group in geometry.triangle_groups:
                    if group.material_index < 0 or group.material_index >= len(mesh.materials):
                        continue
                    start = max(group.tri_first, 0)
                    end = min(start + max(group.tri_count, 0), len(mesh.polygons))
                    for polygon in mesh.polygons[start:end]:
                        polygon.material_index = group.material_index
                mesh.update()
                if self.shade_smooth:
                    for polygon in mesh.polygons:
                        polygon.use_smooth = True
                    mesh.update()
                if self.import_uvs and geometry.uvs and mesh.polygons:
                    uv_layer = mesh.uv_layers.new(name="UVMap")
                    for polygon in mesh.polygons:
                        for loop_index in polygon.loop_indices:
                            vertex_index = mesh.loops[loop_index].vertex_index
                            if vertex_index < len(geometry.uvs):
                                u, v = geometry.uvs[vertex_index]
                                uv_layer.data[loop_index].uv = (u, 1.0 - v) if self.flip_uv_v else (u, v)
                obj = bpy.data.objects.new(geometry.name, mesh)
                obj["gr2_source"] = str(gr2_file.path)
                obj["gr2_vertex_count"] = geometry.vertex_count
                obj["gr2_index_count"] = geometry.index_count
                obj["gr2_vertex_stride"] = geometry.vertex_stride
                obj["gr2_components"] = ",".join(component.name for component in geometry.components)
                obj["gr2_bone_bindings"] = ",".join(binding.name for binding in geometry.bone_bindings)
                if self.import_vertex_groups:
                    groups = [
                        obj.vertex_groups.new(name=binding.name)
                        for binding in geometry.bone_bindings
                    ]
                    for vertex_index, weights in enumerate(geometry.vertex_weights):
                        for item in weights:
                            if item.bone_index < len(groups):
                                groups[item.bone_index].add([vertex_index], item.weight, "ADD")
                armature = _matching_armature(geometry, armatures)
                if armature is not None:
                    modifier = obj.modifiers.new(name="GR2 Armature", type="ARMATURE")
                    modifier.object = armature
                collection.objects.link(obj)
                made += 1

            self.report(
                {"INFO"},
                f"Imported {made} meshes from {gr2_file.path.name}",
            )
            return {"FINISHED"}


    def menu_func_import(self, context):
        self.layout.operator(IMPORT_SCENE_OT_gr2_native.bl_idname, text="Granny2 (.gr2)")


    class EXPORT_SCENE_OT_gr2_native(bpy.types.Operator, ExportHelper):
        bl_idname = "export_scene.gr2_native"
        bl_label = "Export Granny2 Raw (.gr2 WIP)"
        bl_options = {"REGISTER"}

        filename_ext = ".gr2"
        filter_glob: StringProperty(default="*.gr2;*.GR2", options={"HIDDEN"})
        selected_only: BoolProperty(
            name="Selected Only",
            description="Export selected meshes and referenced armatures",
            default=True,
        )
        apply_modifiers: BoolProperty(
            name="Apply Modifiers",
            description="Collect evaluated mesh data before raw GR2 writing",
            default=False,
        )
        scale: FloatProperty(
            name="Scale",
            description="Scale exported vertex positions",
            default=1.0,
            min=0.0001,
            max=10000.0,
        )
        flip_uv_v: BoolProperty(
            name="Flip UV V",
            description="Convert Blender UV V back to Granny image-space V",
            default=True,
        )
        export_compression: EnumProperty(
            name="Compression",
            description="GR2 section compression for export",
            items=(
                ("RAW", "Raw", "Uncompressed GR2"),
                ("BITKNIT2_FAST", "BitKnit2 Fast", "Compress loader-safe main/type sections"),
                ("BITKNIT2", "BitKnit2 Full", "Also compress deformable vertices and indices; slower"),
            ),
            default="RAW",
        )

        def execute(self, context):
            from .gr2.export import collect_export_scene, write_export_manifest
            from .gr2.write import write_bitknit2_gr2, write_raw_gr2

            scene = collect_export_scene(
                context,
                selected_only=self.selected_only,
                apply_modifiers=self.apply_modifiers,
                scale=self.scale,
                flip_uv_v=self.flip_uv_v,
            )
            if not scene.meshes and not scene.animations:
                self.report({"ERROR"}, "No meshes or armature actions available for GR2 export")
                return {"CANCELLED"}

            try:
                if self.export_compression in {"BITKNIT2", "BITKNIT2_FAST"}:
                    write_bitknit2_gr2(self.filepath, scene, full=self.export_compression == "BITKNIT2")
                    compression_name = "BitKnit2"
                else:
                    write_raw_gr2(self.filepath, scene)
                    compression_name = "raw"
            except ValueError as exc:
                self.report({"ERROR"}, str(exc))
                return {"CANCELLED"}
            manifest_path = Path(self.filepath).with_suffix(Path(self.filepath).suffix + ".export.json")
            write_export_manifest(manifest_path, scene, gr2_path=self.filepath)
            self.report(
                {"INFO"},
                (
                    f"Exported {compression_name} GR2: {scene.mesh_count} meshes, {scene.skeleton_count} skeletons, "
                    f"{scene.animation_count} animations, "
                    f"{scene.vertex_count} vertices, {scene.triangle_count} triangles"
                ),
            )
            return {"FINISHED"}


    def menu_func_export(self, context):
        self.layout.operator(EXPORT_SCENE_OT_gr2_native.bl_idname, text="Granny2 Raw WIP (.gr2)")


    def _create_armature_object(context, collection, skeleton, scale, axis_matrix, display_type="STICK", bone_size=1.0):
        from mathutils import Matrix, Quaternion, Vector  # type: ignore

        armature_data = bpy.data.armatures.new(skeleton.name)
        armature_data.display_type = display_type
        armature_obj = bpy.data.objects.new(skeleton.name, armature_data)
        collection.objects.link(armature_obj)

        previous_active = context.view_layer.objects.active
        previous_selected = [obj for obj in context.view_layer.objects if obj.select_get()]
        for obj in previous_selected:
            obj.select_set(False)
        armature_obj.select_set(True)
        context.view_layer.objects.active = armature_obj
        _set_object_mode_safe("EDIT")

        world_matrices = _bone_world_matrices(skeleton, Matrix, Quaternion, Vector, scale, axis_matrix)
        child_map = _bone_child_map(skeleton)
        edit_bones = {}
        for bone in skeleton.bones:
            matrix = world_matrices[bone.index]
            head = matrix.translation
            tail = _bone_tail(skeleton, bone.index, world_matrices, child_map, Vector, scale * bone_size)
            edit_bone = armature_data.edit_bones.new(bone.name)
            edit_bone.head = head
            edit_bone.tail = tail
            edit_bones[bone.index] = edit_bone

        for bone in skeleton.bones:
            if bone.parent_index in edit_bones and bone.index in edit_bones:
                edit_bones[bone.index].parent = edit_bones[bone.parent_index]
        for bone in skeleton.bones:
            edit_bone = edit_bones.get(bone.index)
            if edit_bone is None:
                continue
            roll_axis = world_matrices[bone.index].to_quaternion() @ Vector((0.0, 0.0, 1.0))
            if roll_axis.length > 0.0001:
                edit_bone.align_roll(roll_axis.normalized())

        _set_object_mode_safe("OBJECT")
        for bone in skeleton.bones:
            pose_bone = armature_obj.pose.bones.get(bone.name)
            data_bone = armature_data.bones.get(bone.name)
            if pose_bone is not None:
                pose_bone["gr2_transform_flags"] = bone.transform.flags
                pose_bone["gr2_local_position"] = tuple(bone.transform.position)
                pose_bone["gr2_local_orientation_xyzw"] = tuple(bone.transform.orientation)
            if data_bone is not None and bone.inverse_world_transform:
                data_bone["gr2_inverse_world_transform"] = tuple(bone.inverse_world_transform)
            if data_bone is not None and bone.index < len(world_matrices):
                granny_local = _granny_local_matrix(bone, world_matrices)
                blender_local = _bone_rest_local_matrix(data_bone)
                data_bone["gr2_granny_rest_local"] = _matrix_to_tuple(granny_local)
                data_bone["gr2_axis_remap"] = _matrix_to_tuple(granny_local.inverted() @ blender_local)
        armature_obj.select_set(False)
        for obj in previous_selected:
            obj.select_set(True)
        context.view_layer.objects.active = previous_active
        armature_obj["gr2_bone_count"] = len(skeleton.bones)
        armature_obj["gr2_lod_type"] = skeleton.lod_type
        return armature_obj


    def _create_animation_actions(animation_set, armatures, scene=None):
        if not animation_set.animations:
            return 0
        armature_by_name = {armature.name: armature for armature in armatures}
        track_group_by_name = {track_group.name: track_group for track_group in animation_set.track_groups}
        fallback = armatures[0] if armatures else None
        max_frame = 1
        best_time_step = 0.0
        created = 0
        for animation in animation_set.animations:
            frame_count = max(1, int(round(animation.duration / animation.time_step))) if animation.time_step > 0 else 1
            max_frame = max(max_frame, frame_count + 1)
            if animation.time_step > 0:
                best_time_step = animation.time_step
            targets = [
                (name, armature_by_name[name])
                for name in animation.track_group_names
                if name in armature_by_name
            ]
            if not targets and fallback is not None:
                fallback_name = animation.track_group_names[0] if animation.track_group_names else fallback.name
                targets = [(fallback_name, fallback)]
            for track_group_name, target in targets:
                suffix = "" if len(targets) == 1 else f" ({track_group_name})"
                action = bpy.data.actions.new(_action_name(animation.name) + suffix)
                action.frame_range = (1.0, float(frame_count + 1))
                action["gr2_duration"] = animation.duration
                action["gr2_time_step"] = animation.time_step
                action["gr2_oversampling"] = animation.oversampling
                action["gr2_track_groups"] = track_group_name
                target.animation_data_create()
                target.animation_data.action = action
                scoped_track_groups = (
                    {track_group_name: track_group_by_name[track_group_name]}
                    if track_group_name in track_group_by_name
                    else track_group_by_name
                )
                keyed_bones = _insert_static_pose_keys(
                    action,
                    target,
                    animation,
                    scoped_track_groups,
                    float(frame_count + 1),
                )
                action["gr2_static_keyed_bones"] = keyed_bones
                created += 1
        if scene is not None and max_frame > 1:
            scene.frame_start = 1
            scene.frame_end = max_frame
            scene.frame_set(1)
            if best_time_step > 0:
                fps = max(1, min(240, int(round(1.0 / best_time_step))))
                scene.render.fps = fps
        return created


    def _selected_armatures(context):
        armatures = []
        active = getattr(context.view_layer.objects, "active", None)
        if getattr(active, "type", None) == "ARMATURE":
            armatures.append(active)
        for obj in getattr(context, "selected_objects", []) or []:
            if getattr(obj, "type", None) == "ARMATURE" and obj not in armatures:
                armatures.append(obj)
        return armatures


    def _create_preview_armatures_from_animation(context, collection, animation_set, scale, axis_matrix, display_type="STICK", bone_size=1.0):
        armatures = []
        track_group_by_name = {track_group.name: track_group for track_group in animation_set.track_groups}
        names = set()
        for animation in animation_set.animations:
            for name in animation.track_group_names:
                if name in track_group_by_name:
                    names.add(name)
        if not names:
            names = {track_group.name for track_group in animation_set.track_groups}
        for name in sorted(names):
            track_group = track_group_by_name.get(name)
            if track_group is None or not track_group.transform_tracks:
                continue
            armatures.append(
                _create_preview_armature_from_track_group(
                    context,
                    collection,
                    track_group,
                    scale,
                    axis_matrix,
                    display_type,
                    bone_size,
                )
            )
        return armatures


    def _create_preview_armature_from_track_group(context, collection, track_group, scale, axis_matrix, display_type="STICK", bone_size=1.0):
        from mathutils import Matrix, Quaternion, Vector  # type: ignore

        armature_data = bpy.data.armatures.new(track_group.name or "GR2 Animation Rig")
        armature_data.display_type = display_type
        armature_obj = bpy.data.objects.new(track_group.name or "GR2 Animation Rig", armature_data)
        collection.objects.link(armature_obj)
        armature_obj.show_in_front = True

        _set_object_mode_safe("OBJECT")
        previous_active = context.view_layer.objects.active
        previous_selected = [obj for obj in context.view_layer.objects if obj.select_get()]
        for obj in previous_selected:
            obj.select_set(False)
        armature_obj.select_set(True)
        context.view_layer.objects.active = armature_obj
        _set_object_mode_safe("EDIT")

        tracks = list(track_group.transform_tracks)
        track_by_name = {track.name: track for track in tracks}
        parent_by_name = {track.name: _guess_track_parent(track.name, track_by_name, track_group.name) for track in tracks}
        local_by_name = {track.name: _first_track_local_matrix(track, Matrix, Quaternion, Vector, scale) for track in tracks}
        world_by_name = {}
        pending = set(track_by_name)
        while pending:
            progressed = False
            for name in list(pending):
                parent = parent_by_name.get(name)
                if parent and parent not in world_by_name:
                    continue
                local = local_by_name[name]
                world = (world_by_name[parent] @ local) if parent else local
                world_by_name[name] = axis_matrix.to_4x4() @ world
                pending.remove(name)
                progressed = True
            if not progressed:
                for name in list(pending):
                    world_by_name[name] = axis_matrix.to_4x4() @ local_by_name[name]
                    pending.remove(name)

        children_by_name = {name: [] for name in track_by_name}
        for name, parent in parent_by_name.items():
            if parent in children_by_name:
                children_by_name[parent].append(name)

        edit_bones = {}
        for name in _parent_first_names(track_by_name, parent_by_name):
            world = world_by_name[name]
            edit_bone = armature_data.edit_bones.new(name)
            edit_bone.head = world.translation
            edit_bone.tail = _preview_bone_tail(name, world, world_by_name, children_by_name, Vector, scale * bone_size)
            edit_bone.roll = 0.0
            parent_name = parent_by_name.get(name)
            if parent_name in edit_bones:
                edit_bone.parent = edit_bones[parent_name]
            edit_bones[name] = edit_bone

        _set_object_mode_safe("OBJECT")
        for name, track in track_by_name.items():
            bone = armature_data.bones.get(name)
            if bone is None:
                continue
            bone["gr2_granny_rest_local"] = _matrix_to_tuple(local_by_name[name])
        armature_obj["gr2_preview_from_animation"] = track_group.name
        armature_obj["gr2_bone_count"] = len(track_by_name)
        for obj in previous_selected:
            obj.select_set(True)
        armature_obj.select_set(True)
        context.view_layer.objects.active = armature_obj if previous_active is None else previous_active
        return armature_obj


    def _set_object_mode_safe(mode):
        try:
            if bpy.ops.object.mode_set.poll():
                bpy.ops.object.mode_set(mode=mode)
        except RuntimeError:
            pass


    def _first_track_local_matrix(track, Matrix, Quaternion, Vector, scale):
        position = (0.0, 0.0, 0.0)
        orientation = (0.0, 0.0, 0.0, 1.0)
        if track.position is not None:
            if track.position.control_values:
                position = track.position.control_values[0][:3]
            elif len(track.position.sample_value) >= 3:
                position = track.position.sample_value[:3]
        if track.orientation is not None:
            if track.orientation.control_values:
                orientation = track.orientation.control_values[0][:4]
            elif len(track.orientation.sample_value) >= 4:
                orientation = track.orientation.sample_value[:4]
        x, y, z, w = orientation[:4]
        return Matrix.Translation(Vector(position[:3]) * scale) @ Quaternion((w, x, y, z)).to_matrix().to_4x4()


    def _guess_track_parent(name, track_by_name, root_name):
        if name == root_name or name == "Bip01":
            return None
        candidates = []
        if name.endswith("Nub"):
            candidates.append(name[:-3])
        if name.startswith("Bip01 "):
            rest = name[6:]
            side = rest[:2] if rest[:2] in {"L ", "R "} else ""
            part = rest[2:] if side else rest
            prefix = "Bip01 " + side
            chains = {
                "Pelvis": "Bip01",
                "Spine": "Bip01 Pelvis",
                "Spine1": "Bip01 Spine",
                "Spine2": "Bip01 Spine1",
                "Neck": "Bip01 Spine2",
                "Head": "Bip01 Neck",
                "Clavicle": "Bip01 Spine2",
                "UpperArm": prefix + "Clavicle",
                "Forearm": prefix + "UpperArm",
                "Hand": prefix + "Forearm",
                "Thigh": "Bip01 Pelvis",
                "Calf": prefix + "Thigh",
                "Foot": prefix + "Calf",
                "Toe0": prefix + "Foot",
            }
            if part in chains:
                candidates.append(chains[part])
            if part.startswith("Finger") and side:
                base = part.removesuffix("Nub")
                if base[-1:].isdigit() and len(base) > 7:
                    if base[-1] == "1":
                        candidates.append(prefix + base[:-1])
                    elif base[-1] == "2":
                        candidates.append(prefix + base[:-1] + "1")
                candidates.append(prefix + "Hand")
            if part.startswith("Ponytail"):
                base = part.removesuffix("Nub")
                if base[-1:].isdigit() and len(base) > len("Ponytail1"):
                    candidates.append("Bip01 " + base[:-1])
                candidates.append("Bip01 Head")
        if "_" in name:
            prefix, number = name.rsplit("_", 1)
            if number.isdigit() and int(number) > 1:
                candidates.append(f"{prefix}_{int(number) - 1:02d}")
        for candidate in candidates:
            if candidate in track_by_name and candidate != name:
                return candidate
        return root_name if root_name in track_by_name and root_name != name else None


    def _parent_first_names(track_by_name, parent_by_name):
        ordered = []
        seen = set()

        def visit(name):
            if name in seen:
                return
            parent = parent_by_name.get(name)
            if parent in track_by_name:
                visit(parent)
            seen.add(name)
            ordered.append(name)

        for name in sorted(track_by_name):
            visit(name)
        return ordered


    def _preview_bone_tail(name, world, world_by_name, children_by_name, Vector, scale):
        head = world.translation
        for child_name in children_by_name.get(name, []):
            child_head = world_by_name[child_name].translation
            direction = child_head - head
            if direction.length > 0.001:
                return head + direction.normalized() * max(min(direction.length * 0.35, 6.0 * scale), 0.2 * scale)
        direction = world.to_quaternion() @ Vector((1.0, 0.0, 0.0))
        if direction.length <= 0.001:
            direction = Vector((0.0, 0.25 * scale, 0.0))
        return head + direction.normalized() * max(0.35 * scale, 0.001)


    def _Vector(values):
        from mathutils import Vector  # type: ignore

        return Vector(values)


    def _import_axis_matrix(loaded):
        """Convert GR2 art-tool axes to Blender Z-up axes."""
        from mathutils import Matrix, Vector  # type: ignore
        from .gr2.fixup import PointerRef
        from .gr2.types import summarize_object, summarize_root_object

        root = summarize_root_object(loaded)
        fields = {field["name"]: field for field in root.get("fields", [])}
        art = fields.get("ArtToolInfo")
        if not art or not art.get("target") or not art.get("reference_type"):
            return Matrix.Identity(3)
        art_ref = PointerRef(art["target"]["section"], art["target"]["offset"])
        type_ref = PointerRef(art["reference_type"]["section"], art["reference_type"]["offset"])
        info = summarize_object(loaded, art_ref, type_ref)
        info_fields = {field["name"]: field for field in info.get("fields", [])}

        right = _read_axis_vector(loaded, art_ref.section, info_fields.get("RightVector"))
        up = _read_axis_vector(loaded, art_ref.section, info_fields.get("UpVector"))
        back = _read_axis_vector(loaded, art_ref.section, info_fields.get("BackVector"))
        if right is None or up is None or back is None:
            return Matrix.Identity(3)
        if (up - Vector((0.0, 0.0, 1.0))).length < 0.0001 and (back - Vector((0.0, -1.0, 0.0))).length < 0.0001:
            return Matrix.Identity(3)

        # Blender canonical axes for GR2 data: X=right, Y=-back, Z=up.
        return Matrix(
            (
                (right.x, right.y, right.z),
                (-back.x, -back.y, -back.z),
                (up.x, up.y, up.z),
            )
        )


    def _read_axis_vector(loaded, section, field):
        if not field:
            return None
        from mathutils import Vector  # type: ignore
        from .gr2.fixup import PointerRef
        import struct

        ref = PointerRef(section, field["offset"])
        try:
            values = struct.unpack("<3f", loaded.read_ref(ref, 12, fixed=False))
        except Exception:
            return None
        return Vector(values)


    def _insert_static_pose_keys(action, armature, animation, track_group_by_name, end_frame):
        keyed_bones = set()
        for track_group_name in animation.track_group_names:
            track_group = track_group_by_name.get(track_group_name)
            if track_group is None:
                continue
            for track in track_group.transform_tracks:
                pose_bone = armature.pose.bones.get(track.name)
                if pose_bone is None:
                    continue
                frames, locations, rotations = _track_pose_basis_samples(
                    armature,
                    track,
                    animation.duration,
                    animation.time_step,
                    end_frame,
                )
                if not frames:
                    continue
                if locations:
                    data_path = _bone_data_path(track.name, "location")
                    for axis in range(3):
                        _add_keyed_fcurve(action, armature, data_path, axis, frames, [value[axis] for value in locations])
                if rotations:
                    pose_bone.rotation_mode = "QUATERNION"
                    data_path = _bone_data_path(track.name, "rotation_quaternion")
                    for axis in range(4):
                        _add_keyed_fcurve(action, armature, data_path, axis, frames, [value[axis] for value in rotations])
                keyed_bones.add(track.name)
        return len(keyed_bones)


    def _track_pose_basis_samples(armature, track, duration, time_step, end_frame):
        from .gr2.animation import sample_curve_values

        count = 0
        position_values = []
        orientation_values = []
        if track.position is not None:
            if track.position.control_values:
                _, position_values = sample_curve_values(track.position, duration, time_step)
            elif len(track.position.sample_value) >= 3:
                position_values = [track.position.sample_value[:3], track.position.sample_value[:3]]
            count = max(count, len(position_values))
        if track.orientation is not None:
            if track.orientation.control_values:
                _, orientation_values = sample_curve_values(track.orientation, duration, time_step)
            elif len(track.orientation.sample_value) >= 4:
                orientation_values = [track.orientation.sample_value[:4], track.orientation.sample_value[:4]]
            count = max(count, len(orientation_values))
        if count <= 0:
            return (), (), ()

        rest_position, rest_orientation = _rest_local_transform(armature, track.name)
        positions = _expand_samples(position_values, count, rest_position)
        orientations = _expand_samples(orientation_values, count, rest_orientation)
        frames = _sample_frames(count) if count > 2 else (1.0, end_frame)
        locations = []
        rotations = []
        for position, orientation in zip(positions, orientations):
            location, rotation = _to_pose_basis_transform(armature, track.name, position, orientation)
            locations.append(location)
            rotations.append(rotation)
        return frames, locations, rotations


    def _expand_samples(values, count, fallback):
        if not values:
            return [fallback] * count
        if len(values) >= count:
            return list(values[:count])
        return list(values) + [values[-1]] * (count - len(values))


    def _rest_local_transform(armature, bone_name):
        matrix = _granny_rest_local_matrix(armature, bone_name)
        if matrix is None:
            return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)
        quat = matrix.to_quaternion()
        return tuple(matrix.translation), (quat.x, quat.y, quat.z, quat.w)


    def _to_pose_basis_transform(armature, bone_name, position, orientation):
        from mathutils import Matrix, Quaternion, Vector  # type: ignore

        rest = _granny_rest_local_matrix(armature, bone_name)
        remap = _axis_remap_matrix(armature, bone_name)
        if rest is None:
            x, y, z, w = orientation[:4]
            return tuple(position[:3]), (w, x, y, z)
        x, y, z, w = orientation[:4]
        local = Matrix.Translation(Vector(position[:3])) @ Quaternion((w, x, y, z)).to_matrix().to_4x4()
        basis = rest.inverted() @ local
        if remap is not None:
            basis = remap.inverted() @ basis @ remap
        rotation = basis.to_quaternion()
        return tuple(basis.translation), (rotation.w, rotation.x, rotation.y, rotation.z)


    def _granny_rest_local_matrix(armature, bone_name):
        bone = armature.data.bones.get(bone_name)
        if bone is None:
            return None
        return _matrix_from_tuple(bone.get("gr2_granny_rest_local"))


    def _axis_remap_matrix(armature, bone_name):
        bone = armature.data.bones.get(bone_name)
        if bone is None:
            return None
        return _matrix_from_tuple(bone.get("gr2_axis_remap"))


    def _bone_rest_local_matrix(bone):
        if bone.parent is None:
            return bone.matrix_local.copy()
        return bone.parent.matrix_local.inverted() @ bone.matrix_local


    def _granny_local_matrix(bone, world_matrices):
        matrix = world_matrices[bone.index].copy()
        if 0 <= bone.parent_index < len(world_matrices):
            return world_matrices[bone.parent_index].inverted() @ matrix
        return matrix


    def _matrix_to_tuple(matrix):
        return tuple(float(matrix[row][column]) for row in range(4) for column in range(4))


    def _matrix_from_tuple(values):
        if values is None or len(values) != 16:
            return None
        from mathutils import Matrix  # type: ignore

        return Matrix(
            (
                values[0:4],
                values[4:8],
                values[8:12],
                values[12:16],
            )
        )


    def _rest_local_matrix(armature, bone_name):
        bone = armature.data.bones.get(bone_name)
        if bone is None:
            return None
        if bone.parent is None:
            return bone.matrix_local.copy()
        return bone.parent.matrix_local.inverted() @ bone.matrix_local


    def _sample_frames(sample_count):
        return [float(index + 1) for index in range(sample_count)]


    def _add_static_fcurve(action, armature, data_path, array_index, frames, value):
        _add_keyed_fcurve(action, armature, data_path, array_index, frames, [value] * len(frames))


    def _add_keyed_fcurve(action, armature, data_path, array_index, frames, values):
        if not frames or not values:
            return
        fcurve = _new_action_fcurve(action, armature, data_path, array_index)
        fcurve.keyframe_points.add(len(frames))
        for point, frame, value in zip(fcurve.keyframe_points, frames, values):
            point.co = (frame, value)
            point.interpolation = "LINEAR"
        fcurve.extrapolation = "CONSTANT"
        fcurve.update()


    def _new_action_fcurve(action, armature, data_path, array_index):
        if hasattr(action, "fcurves"):
            return action.fcurves.new(data_path=data_path, index=array_index)
        return action.fcurve_ensure_for_datablock(armature, data_path, index=array_index)


    def _bone_data_path(bone_name, prop):
        escaped = bone_name.replace("\\", "\\\\").replace('"', '\\"')
        return f'pose.bones["{escaped}"].{prop}'


    def _action_name(name):
        text = str(name or "GR2 Action").replace("\\", "/").rstrip("/")
        return text.rsplit("/", 1)[-1] or "GR2 Action"


    def _bone_world_matrices(skeleton, Matrix, Quaternion, Vector, scale, axis_matrix):
        inverse_world_matrices = _bone_inverse_world_matrices(skeleton, Matrix, Vector, scale, axis_matrix)
        if inverse_world_matrices is not None:
            return inverse_world_matrices
        matrices = []
        for bone in skeleton.bones:
            x, y, z, w = bone.transform.orientation
            local = Matrix.Translation(Vector(bone.transform.position) * scale) @ Quaternion((w, x, y, z)).to_matrix().to_4x4()
            if 0 <= bone.parent_index < len(matrices):
                matrices.append(matrices[bone.parent_index] @ local)
            else:
                matrices.append(local)
        return [axis_matrix.to_4x4() @ matrix for matrix in matrices]


    def _bone_inverse_world_matrices(skeleton, Matrix, Vector, scale, axis_matrix):
        matrices = []
        for bone in skeleton.bones:
            values = bone.inverse_world_transform
            if len(values) != 16:
                return None
            try:
                inverse_world = Matrix(
                    (
                        values[0:4],
                        values[4:8],
                        values[8:12],
                        values[12:16],
                    )
                ).transposed()
                world = inverse_world.inverted()
            except Exception:
                return None
            world.translation = Vector(world.translation) * scale
            matrices.append(axis_matrix.to_4x4() @ world)
        return matrices


    def _bone_child_map(skeleton):
        child_map = {bone.index: [] for bone in skeleton.bones}
        for bone in skeleton.bones:
            if bone.parent_index in child_map:
                child_map[bone.parent_index].append(bone.index)
        return child_map


    def _bone_tail(skeleton, bone_index, world_matrices, child_map, Vector, scale):
        head = world_matrices[bone_index].translation
        matrix_direction = world_matrices[bone_index].to_quaternion() @ Vector((0.0, 1.0, 0.0))
        if matrix_direction.length > 0.0001:
            length = _bone_display_length(skeleton, bone_index, world_matrices, child_map, scale)
            return head + matrix_direction.normalized() * length
        return head + Vector((0.0, max(0.25 * scale, 0.001), 0.0))


    def _bone_display_length(skeleton, bone_index, world_matrices, child_map, scale):
        head = world_matrices[bone_index].translation
        for child_index in child_map.get(bone_index, []):
            child_head = world_matrices[child_index].translation
            if (child_head - head).length > 0.0001:
                return max(min((child_head - head).length * 0.25, 6.0 * scale), 0.35 * scale)
        parent_index = skeleton.bones[bone_index].parent_index
        if 0 <= parent_index < len(world_matrices):
            direction = head - world_matrices[parent_index].translation
            if direction.length > 0.0001:
                return max(min(direction.length * 0.20, 4.0 * scale), 0.35 * scale)
        return max(0.35 * scale, 0.001)


    def _matching_armature(geometry, armatures):
        if not geometry.bone_bindings:
            return None
        binding_names = {binding.name for binding in geometry.bone_bindings}
        best = None
        best_count = 0
        for armature in armatures:
            bone_names = {bone.name for bone in armature.data.bones}
            count = len(binding_names & bone_names)
            if count > best_count:
                best = armature
                best_count = count
        return best if best_count else None


    def _create_blender_material(material, gr2_path, texture_roots, *, load_textures):
        from .gr2.texture import resolve_texture_path

        blend_material = bpy.data.materials.new(material.name or "GR2 Material")
        blend_material.diffuse_color = _material_color(material.index)
        blend_material["gr2_material_index"] = material.index
        if material.texture_file:
            blend_material["gr2_texture_file"] = material.texture_file
            resolved = resolve_texture_path(material.texture_file, Path(gr2_path), texture_roots)
            if resolved is not None:
                blend_material["gr2_texture_resolved"] = str(resolved)
                if load_textures:
                    _attach_image_texture(blend_material, resolved)
        if material.texture_size:
            blend_material["gr2_texture_width"] = material.texture_size[0]
            blend_material["gr2_texture_height"] = material.texture_size[1]
        return blend_material


    def _material_color(index):
        palette = (
            (0.72, 0.68, 0.60, 1.0),
            (0.56, 0.67, 0.82, 1.0),
            (0.70, 0.55, 0.50, 1.0),
            (0.48, 0.70, 0.58, 1.0),
            (0.78, 0.62, 0.38, 1.0),
            (0.62, 0.56, 0.76, 1.0),
        )
        return palette[index % len(palette)]


    def _attach_image_texture(material, image_path):
        material.use_nodes = True
        image = bpy.data.images.load(str(image_path), check_existing=True)
        nodes = material.node_tree.nodes
        links = material.node_tree.links
        image_node = nodes.new(type="ShaderNodeTexImage")
        image_node.image = image
        principled = nodes.get("Principled BSDF")
        if principled is not None:
            input_socket = principled.inputs.get("Base Color")
            if input_socket is not None:
                links.new(image_node.outputs["Color"], input_socket)


    def _parse_texture_roots(raw):
        roots = []
        for item in raw.split(";"):
            text = item.strip()
            if text:
                roots.append(Path(text).expanduser())
        return tuple(roots)


    def register():
        bpy.utils.register_class(IMPORT_SCENE_OT_gr2_native)
        bpy.utils.register_class(EXPORT_SCENE_OT_gr2_native)
        bpy.types.TOPBAR_MT_file_import.append(menu_func_import)
        bpy.types.TOPBAR_MT_file_export.append(menu_func_export)


    def unregister():
        bpy.types.TOPBAR_MT_file_export.remove(menu_func_export)
        bpy.types.TOPBAR_MT_file_import.remove(menu_func_import)
        bpy.utils.unregister_class(EXPORT_SCENE_OT_gr2_native)
        bpy.utils.unregister_class(IMPORT_SCENE_OT_gr2_native)

else:

    def register():
        return None


    def unregister():
        return None
